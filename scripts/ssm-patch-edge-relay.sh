#!/bin/bash
# Hot-patch shared edge: kick OBS when relay-target is not ready.
# Quota, reconnect exhaustion, and a spot that is not up must not leave OBS
# showing "connected". An empty API response (blip) does not kick.
# Usage: INSTANCE_ID=i-xxx REGION=eu-north-1 ./scripts/ssm-patch-edge-relay.sh
set -euo pipefail
INSTANCE_ID="${INSTANCE_ID:?set INSTANCE_ID}"
REGION="${REGION:-eu-north-1}"

PARAMS=$(mktemp)
trap 'rm -f "$PARAMS"' EXIT
python3 - <<'PY' > "$PARAMS"
import json
script = r"""
set -euo pipefail
# HOOK / RELAY_URL / EVENT_URL are exported by streamclip-edge-on-ready for the relay child.

cat > /usr/local/bin/streamclip-edge-relay <<'RELAY'
#!/bin/bash
# Push to the per-org spot only when relay-target is ready.
# Otherwise kick the OBS publisher so it cannot stay "connected".
PATH_NAME="$1"
SAFE=$(echo "$PATH_NAME" | tr '/:' '__')
mkdir -p /var/run/streamclip
PIDFILE="/var/run/streamclip/relay_${SAFE}.pid"
if [ -f "$PIDFILE" ] && kill -0 "$(cat "$PIDFILE")" 2>/dev/null; then
  exit 0
fi
echo $$ > "$PIDFILE"
trap 'rm -f "$PIDFILE"' EXIT

kick_publisher() {
  python3 - "$1" <<'KICK'
import json, sys, urllib.request
name = sys.argv[1]

def get(url):
    try:
        with urllib.request.urlopen(url, timeout=3) as resp:
            return json.load(resp)
    except Exception:
        return {}

def post(url):
    req = urllib.request.Request(url, data=b"{}", method="POST")
    req.add_header("Content-Type", "application/json")
    try:
        urllib.request.urlopen(req, timeout=3).read()
        return True
    except Exception:
        return False

kicked = 0
conns = get("http://127.0.0.1:9997/v3/rtmpconns/list")
for item in conns.get("items") or []:
    if str(item.get("path") or "") == name:
        if post("http://127.0.0.1:9997/v3/rtmpconns/kick/" + str(item.get("id") or "")):
            kicked += 1
print("kicked=" + str(kicked))
KICK
}

while true; do
TARGET=""
ATTEMPT=0
while true; do
  ATTEMPT=$((ATTEMPT + 1))
  RESP=$(curl -fsS -G -H "X-Streamclip-Ingest-Secret: $HOOK" \
    --data-urlencode "path=$PATH_NAME" "$RELAY_URL" || true)
  TARGET=$(printf '%s' "$RESP" | sed -n 's/.*"rtmp_push_url"[[:space:]]*:[[:space:]]*"\([^"]*\)".*/\1/p')
  STATUS=$(printf '%s' "$RESP" | sed -n 's/.*"status"[[:space:]]*:[[:space:]]*"\([^"]*\)".*/\1/p')
  if [ "$STATUS" = "ready" ] && [ -n "$TARGET" ]; then
    # Tunnel granted. Ask for the speech spot now; the first segment is 5 minutes.
    ASR_URL="${EVENT_URL%/event}/asr"
    curl -fsS -m 8 -H "X-Streamclip-Ingest-Secret: $HOOK" "$ASR_URL" >/dev/null 2>&1 || true
    break
  fi
  # API blip: no status parsed. Do not drop OBS on a transient failure.
  if [ -z "$STATUS" ]; then
    if [ $((ATTEMPT % 20)) -eq 0 ]; then
      echo "relay api unreachable path=$PATH_NAME attempt=$ATTEMPT" >&2
    fi
    sleep 3
    continue
  fi
  # Quota, reconnect exhausted, spot not ready, or any other refusal.
  echo "relay disconnect path=$PATH_NAME status=$STATUS" >&2
  kick_publisher "$PATH_NAME"
  exit 0
done
curl -fsS -X POST -H Content-Type:application/json \
  -H "X-Streamclip-Ingest-Secret: $HOOK" \
  -d "{\"event\":\"publisher_ready\",\"path\":\"$PATH_NAME\",\"protocol\":\"rtmp\"}" \
  "$EVENT_URL" || true
# If the push to the spot stalls or drops while OBS is still publishing
# here, kill ffmpeg and open a new push. Do not wait for OBS to reconnect.
PROGRESS="/var/run/streamclip/relay_${SAFE}.progress"
rm -f "$PROGRESS"
ffmpeg -hide_banner -loglevel warning -nostats \
  -rtsp_transport tcp -fflags +genpts+igndts -use_wallclock_as_timestamps 1 \
  -i "rtsp://127.0.0.1:8554/$PATH_NAME" \
  -c copy -f flv -flvflags no_duration_filesize \
  -rw_timeout 20000000 \
  -progress "$PROGRESS" \
  "$TARGET" >>/var/log/streamclip-relay.log 2>&1 &
FF_PID=$!
LAST=0
STALL=0
HEARTBEAT=0
while kill -0 "$FF_PID" 2>/dev/null; do
  sleep 2
  HEARTBEAT=$((HEARTBEAT + 2))
  # While the push is healthy, tell the API OBS is still here so a flap
  # can resume. A refusal (quota, reconnect budget, spot not ready) kicks.
  if [ "$HEARTBEAT" -ge 30 ]; then
    HEARTBEAT=0
    RESP=$(curl -fsS -G -H "X-Streamclip-Ingest-Secret: $HOOK" \
      --data-urlencode "path=$PATH_NAME" --max-time 8 \
      "$RELAY_URL" || true)
    STATUS=$(printf '%s' "$RESP" | sed -n 's/.*"status"[[:space:]]*:[[:space:]]*"\([^"]*\)".*/\1/p')
    # Same rule as the wait loop: a real refusal drops OBS. An empty body
    # (API blip) leaves the push alone.
    if [ -n "$STATUS" ] && [ "$STATUS" != "ready" ]; then
      echo "relay disconnect during push path=$PATH_NAME status=$STATUS" >&2
      kill -TERM "$FF_PID" 2>/dev/null || true
      kick_publisher "$PATH_NAME"
      exit 0
    fi
  fi
  CUR=$(sed -n 's/^total_size=//p' "$PROGRESS" 2>/dev/null | tail -1)
  case "$CUR" in
    ''|*[!0-9]*) CUR=0 ;;
  esac
  if [ "$CUR" -gt "$LAST" ]; then
    LAST=$CUR
    STALL=0
  else
    STALL=$((STALL + 2))
  fi
  MAX_STALL=20
  [ "$LAST" -eq 0 ] && MAX_STALL=30
  if [ "$STALL" -ge "$MAX_STALL" ]; then
    echo "relay reconnect path=$PATH_NAME bytes=$LAST stall=$STALL" >&2
    kill -TERM "$FF_PID" 2>/dev/null || true
    sleep 1
    kill -KILL "$FF_PID" 2>/dev/null || true
    break
  fi
done
wait "$FF_PID" 2>/dev/null || echo "relay push ended path=$PATH_NAME" >&2
# OBS gone: stop republishing publisher_ready. A stall while the path is
# still ready (spot push died) keeps looping.
if ! python3 - "$PATH_NAME" <<'PATHS'
import json, sys, urllib.request
name = sys.argv[1]
try:
    with urllib.request.urlopen("http://127.0.0.1:9997/v3/paths/list", timeout=2) as resp:
        data = json.load(resp)
except Exception:
    sys.exit(0)
for item in data.get("items") or []:
    if item.get("name") == name and item.get("ready"):
        sys.exit(0)
sys.exit(1)
PATHS
then
  echo "relay publisher gone path=$PATH_NAME" >&2
  exit 0
fi
sleep 2
done
RELAY
chmod +x /usr/local/bin/streamclip-edge-relay
echo edge_relay_patched
head -n 5 /usr/local/bin/streamclip-edge-relay
"""
print(json.dumps({"commands": [script]}))
PY

aws ssm send-command \
  --region "$REGION" \
  --instance-ids "$INSTANCE_ID" \
  --document-name "AWS-RunShellScript" \
  --parameters "file://$PARAMS" \
  --output json \
  --query 'Command.CommandId'
