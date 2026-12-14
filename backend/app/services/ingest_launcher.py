"""Launch / terminate dedicated t4g.medium spot instances for ingest.

Each organization gets its own EC2 (unique public IP). There is no shared
fallback host: if launch fails, resolve fails.
"""

from __future__ import annotations

import ast
import asyncio
import gzip
import re
import shlex
import time
import uuid
from dataclasses import dataclass
from pathlib import Path
from typing import Protocol

import structlog

from app.core.config import Settings

log = structlog.get_logger(__name__)

# Gzipped user-data must stay under EC2's 16 KiB raw limit. botocore
# base64-encodes it; the encoded form must also stay under 25600 bytes.
USER_DATA_GZIP_LIMIT = 16384

# Spot pools are per type. When t4g.medium is gone in every AZ, try another
# Graviton shape (same arm64 AMI) before giving up on the live.
_SPOT_TYPE_FALLBACKS = ("t4g.large", "m7g.large", "c6g.large")

# Packed into user-data (full prompt stays in ingest_onbox_analyze.py for editing).
# Keep this tiny — every byte counts against EC2's 16 KiB gzip user-data cap.
_PACKED_SYSTEM_PROMPT = (
    # Keep this short — AFK + facecam rules must fit the 16 KiB gzip cap.
    # Sample xy is (1,1) on purpose: Luna used to echo (1400,480) and crop
    # gameplay into the facecam pane. onbox/_parse_camera rejects (1,1).
    'SYSTEM_PROMPT="""5m 60s. Motion only;no AFK. '
    "Sleeping facecam, game behind: presence=asleep, omit. "
    "0.85+ only with payoff outcome|reveal|punchline|attention. No result: omit. "
    "peak_ms at 30s. "
    "Cam xy 1920x1080, no echo. JSON:"
    '{"presence":"awake","camera":{"detected":true,"x":1,"y":1},'
    '"moments":[{"start_ms":0,"end_ms":60000,"peak_ms":30000,"score":0.8,"payoff":"outcome","title":"t",'
    '"description":"#t","hashtags":["#t"],"category":"c"}]}"""\n'
)
_DEFAULT_BEDROCK_MODEL = "global.openai.gpt-6-luna"


class _PackStripper(ast.NodeTransformer):
    """Drop docstrings and type annotations so packed sources gzip smaller."""

    def _strip_doc(self, node: ast.AST) -> ast.AST:
        body = getattr(node, "body", None)
        if (
            body
            and isinstance(body[0], ast.Expr)
            and isinstance(getattr(body[0], "value", None), ast.Constant)
            and isinstance(body[0].value.value, str)
        ):
            node.body = body[1:] or [ast.Pass()]
        return node

    def _strip_args(self, node: ast.AST) -> None:
        args = getattr(node, "args", None)
        if args is None:
            return
        for arg in list(args.posonlyargs) + list(args.args) + list(args.kwonlyargs):
            arg.annotation = None
        if args.vararg is not None:
            args.vararg.annotation = None
        if args.kwarg is not None:
            args.kwarg.annotation = None
        if hasattr(node, "returns"):
            node.returns = None

    def visit_Module(self, node: ast.Module) -> ast.AST:
        self.generic_visit(node)
        return self._strip_doc(node)

    def visit_FunctionDef(self, node: ast.FunctionDef) -> ast.AST:
        self.generic_visit(node)
        self._strip_args(node)
        return self._strip_doc(node)

    def visit_AsyncFunctionDef(self, node: ast.AsyncFunctionDef) -> ast.AST:
        self.generic_visit(node)
        self._strip_args(node)
        return self._strip_doc(node)

    def visit_ClassDef(self, node: ast.ClassDef) -> ast.AST:
        self.generic_visit(node)
        return self._strip_doc(node)

    def visit_AnnAssign(self, node: ast.AnnAssign) -> ast.AST | None:
        self.generic_visit(node)
        if node.value is None:
            return None
        return ast.Assign(targets=[node.target], value=node.value)


def _strip_docstrings(src: str) -> str:
    """Shorten sources for the 16 KiB user-data cap without token rewriting.

    tokenize.untokenize dropped indentation that Python 3.9 rejects, so the
    agent on AL2023 never bound :8080. ast.unparse keeps a valid program.
    """
    tree = _PackStripper().visit(ast.parse(src))
    ast.fix_missing_locations(tree)
    cleaned = ast.unparse(tree)
    # Drop unused typing import after annotation stripping.
    cleaned = cleaned.replace("from typing import Any\n", "")
    cleaned = cleaned.replace("from __future__ import annotations\n", "")
    if not cleaned.endswith("\n"):
        cleaned += "\n"
    compile(cleaned, "<ingest-userdata>", "exec")
    return cleaned


def _strip_shell_comments(src: str) -> str:
    """Drop # comments and blank lines. Keep shebangs for embedded scripts."""
    kept: list[str] = []
    for line in src.splitlines():
        stripped = line.lstrip()
        if not stripped:
            continue
        if stripped.startswith("#") and not stripped.startswith("#!"):
            continue
        kept.append(line.rstrip())
    return "\n".join(kept) + ("\n" if kept else "")


@dataclass(frozen=True, slots=True)
class LaunchResult:
    instance_id: str
    public_hostname: str


@dataclass(frozen=True, slots=True)
class InstanceView:
    """Live EC2 state. `missing` means AWS no longer has this instance id."""

    state: str
    public_hostname: str | None

    @property
    def usable(self) -> bool:
        return self.state in {"pending", "running"}


class SpotLauncher(Protocol):
    async def launch(
        self,
        *,
        organization_id: uuid.UUID,
        node_name: str,
        mode: str = "watch",
        channel: str = "",
        watch_path: str = "",
        stream_url: str = "",
        rewind_url: str = "",
        platform: str = "twitch",
    ) -> LaunchResult: ...

    async def terminate(self, *, instance_id: str) -> None: ...

    async def describe_instance(self, *, instance_id: str) -> InstanceView: ...


class FakeSpotLauncher:
    """Deterministic unique hosts for tests / local without AWS."""

    def __init__(self) -> None:
        self.launched: dict[str, str] = {}

    async def launch(
        self,
        *,
        organization_id: uuid.UUID,
        node_name: str,
        mode: str = "watch",
        channel: str = "",
        watch_path: str = "",
        stream_url: str = "",
        rewind_url: str = "",
        platform: str = "twitch",
    ) -> LaunchResult:
        import hashlib

        _ = (organization_id, mode, channel, watch_path, stream_url, rewind_url, platform)
        # Stable for a given node name (relaunch) and different for each live slot.
        digest = hashlib.sha256(node_name.encode()).hexdigest()[:12]
        instance_id = f"i-fake-{digest}"
        host = f"{digest}.ingest.test"
        self.launched[instance_id] = host
        return LaunchResult(instance_id=instance_id, public_hostname=host)

    async def terminate(self, *, instance_id: str) -> None:
        self.launched.pop(instance_id, None)

    async def describe_instance(self, *, instance_id: str) -> InstanceView:
        host = self.launched.get(instance_id)
        if host is None:
            return InstanceView(state="missing", public_hostname=None)
        return InstanceView(state="running", public_hostname=host)


class AwsSpotLauncher:
    """RunInstances / TerminateInstances for per-org MediaMTX spots."""

    def __init__(self, settings: Settings) -> None:
        self._settings = settings

    def _client(self, *, max_attempts: int | None = None):  # noqa: ANN202
        from app.aws.session import boto3_session

        extra: dict = {}
        if max_attempts is not None:
            from botocore.config import Config

            # Capacity misses are handled by trying the next AZ / type.
            # The default retry mode burns the 60s function budget first.
            extra["config"] = Config(
                retries={"max_attempts": max_attempts, "mode": "standard"}
            )
        return boto3_session(self._settings).client(
            "ec2",
            region_name=self._settings.ingest_ec2_region
            or self._settings.s3_region
            or "eu-north-1",
            **extra,
        )

    @staticmethod
    def _safe_http_url(raw: str) -> str:
        value = (raw or "").strip()
        if value and (
            "\n" in value
            or "\r" in value
            or not re.match(r"^https?://[^\s\"']+$", value)
        ):
            return ""
        return value

    def _boot_env_text(
        self,
        *,
        mode: str = "watch",
        channel: str = "",
        watch_path: str = "",
        stream_url: str = "",
        rewind_url: str = "",
        platform: str = "twitch",
    ) -> str:
        """Shell env for the spot. Stays in user-data, never in the media bucket."""
        settings = self._settings
        auth_url = (settings.ingest_api_auth_url or "").strip()
        event_url = (settings.ingest_api_event_url or "").strip()
        if not event_url and auth_url:
            event_url = auth_url.replace("/auth", "/event")
        hook = (
            settings.ingest_hook_secret.get_secret_value()
            if settings.ingest_hook_secret
            else ""
        )
        auth_with_secret = f"{auth_url}?ingest_secret={hook}" if auth_url else ""
        safe_url = self._safe_http_url(stream_url)
        safe_rewind = self._safe_http_url(rewind_url)
        if safe_rewind == safe_url:
            safe_rewind = ""
        twitch_login = channel if re.fullmatch(r"[a-z0-9_]{3,25}", channel) else ""
        # Twitch live URL is rebuilt from CH on the box so STREAM_URL can be
        # omitted — frees user-data for an optional REWIND_URL (growing VOD).
        twitch_derived = platform == "twitch" and bool(twitch_login)
        watch_ready = bool(
            mode == "watch"
            and watch_path
            and (safe_url or twitch_derived)
        )
        values = {
            "HOOK": hook,
            "EVENT_URL": event_url,
            "S3_BUCKET": (settings.s3_bucket or "").strip(),
            "AWS_REGION": (
                settings.ingest_ec2_region or settings.s3_region or "eu-north-1"
            ),
            "AUTH_HTTP_ADDRESS": auth_with_secret,
            "MODE": "watch" if watch_ready else "rtmp",
        }
        asr_provider = (settings.asr_provider or "whisper").strip()
        if asr_provider and asr_provider != "whisper":
            values["ASR_PROVIDER"] = asr_provider
        # ASR_MODEL lives on the shared Whisper spot, not this ingest box.
        bedrock_region = (settings.bedrock_region or "eu-north-1").strip()
        # Collapse AZ suffixes (eu-north-1a) — onbox already maps them, and the
        # shorter value frees gzip room under the 16 KiB user-data cap.
        if bedrock_region.startswith("eu-north-1"):
            bedrock_region = "eu-north-1"
        if bedrock_region and bedrock_region != "eu-north-1":
            values["BEDROCK_REGION"] = bedrock_region
        # Luna model id stays hardcoded in onbox — never embed BEDROCK_MODEL in
        # user-data (prod overrides were blowing the 16 KiB gzip cap).
        if twitch_login:
            values["CH"] = twitch_login
        elif watch_ready and channel and "\n" not in channel and "\r" not in channel:
            # Non-Twitch handles still go on the box for logging / fallbacks.
            values["CH"] = channel.strip().lstrip("@#")
        if watch_ready and watch_path:
            values["WATCH_PATH"] = watch_path
        if watch_ready and safe_url and not twitch_derived:
            values["STREAM_URL"] = safe_url
        if watch_ready and safe_rewind:
            values["REWIND_URL"] = safe_rewind
        lines = []
        for key, value in values.items():
            if "\n" in value or "\r" in value:
                raise RuntimeError(f"{key} contains a newline")
            lines.append(f"{key}={shlex.quote(value)}")
        return "\n".join(lines) + "\n"

    def _packed_agent_source(self, *, compact: bool = False) -> str:
        """Agent source embedded in user-data.

        The dashboard stylesheet is replaced with a short page so the gzipped
        payload stays under the soft 16 KiB budget. Behavior of /health and
        /status is unchanged; the page shows the same JSON.
        """
        text = Path(__file__).with_name("ingest_agent.py").read_text()
        start = text.index("\ndef _render_html")
        end = text.index("\nclass Handler")
        stub = (
            "\ndef _render_html(title,payload,*,page):return b'<pre></pre>'\n"
            if compact
            else """
def _render_html(title: str, payload: dict, *, page: str) -> bytes:
    body = html.escape(json.dumps(payload, default=str))
    return f"<pre>{body}</pre>".encode()

"""
        )
        packed = text[:start] + stub + text[end:]
        packed = _strip_docstrings(packed)
        if compact:
            # compact stub does not use html; drop the import to free gzip room.
            packed = packed.replace("import html\n", "")
        if "def _supervise_loops" not in packed or "class Handler" not in packed:
            raise RuntimeError("packed agent is missing the HTTP handler")
        return packed

    def _packed_onbox_source(self) -> str:
        text = Path(__file__).with_name("ingest_onbox_analyze.py").read_text()
        start = text.index("SYSTEM_PROMPT = ")
        end = text.index("\n\n\ndef _log")
        text = text[:start] + _PACKED_SYSTEM_PROMPT + text[end + 1 :]  # keep one blank
        return _strip_docstrings(text)

    def _user_data_script(
        self,
        *,
        mode: str = "watch",
        channel: str = "",
        watch_path: str = "",
        stream_url: str = "",
        rewind_url: str = "",
        platform: str = "twitch",
    ) -> str:
        """Self-contained boot script. Nothing is written to the media bucket."""
        region = (
            self._settings.ingest_ec2_region or self._settings.s3_region or "eu-north-1"
        )
        safe_url = self._safe_http_url(stream_url)
        twitch_login = channel if re.fullmatch(r"[a-z0-9_]{3,25}", channel) else ""
        watch_ready = bool(
            mode == "watch" and watch_path and (safe_url or (platform == "twitch" and twitch_login))
        )
        env_text = self._boot_env_text(
            mode=mode,
            channel=channel,
            watch_path=watch_path,
            stream_url=stream_url,
            rewind_url=rewind_url,
            platform=platform,
        )
        # Agent + analyzer are fetched at boot (see boot_bundle_gzip). Embedding
        # them here sits on the wrong side of EC2's 16 KiB gzip user-data cap,
        # and RunInstances then fails before any highlight can be cut.
        want_rewind = bool(self._safe_http_url(rewind_url)) and watch_ready
        bootstrap = _strip_shell_comments(
            self._bootstrap_script(region, with_rewind=want_rewind)
        )
        if not env_text.endswith("\n"):
            env_text += "\n"
        if "\nE\n" in f"\n{env_text}\n":
            raise RuntimeError("agent.env contains the user-data end marker")
        watch_boot = ""
        if watch_ready:
            # Retry Streamlink→local RTMP until the platform is live. Publish
            # opens MediaMTX auth (marks live) and feeds dashboard HLS.
            # --ignore-installed: AL2023 ships requests via rpm; a plain pip
            # install aborts with "Cannot uninstall requests… RECORD file not
            # found" and the ||: left Streamlink missing while the loop ran.
            watch_boot = (
                "python3 -m pip -q install --ignore-installed streamlink||"
                " pip3 -q install --ignore-installed streamlink||:\n"
                "nohup bash -c '. /etc/streamclip/agent.env;"
                'L=${STREAM_URL:-};[ -z "$L" ]&&[ -n "$CH" ]&&L=https://twitch.tv/$CH;'
                '[ -n "$WATCH_PATH" ]&&[ -n "$L" ]||exit 0;'
                'SL=$(command -v streamlink||echo python3\\ -m\\ streamlink);'
                "while :;do "
                '$SL --hls-live-restart "$L" best -O|'
                "ffmpeg -v error -i pipe:0 -c copy -f flv "
                "rtmp://127.0.0.1:1935/$WATCH_PATH;sleep 8;done' &\n"
            )
        # Concatenate. An f-string would interpret braces in the Python sources.
        return (
            "#!/bin/bash\n"
            "set -eo pipefail\n"
            "umask 077\n"
            "mkdir -p /etc/mediamtx /var/lib/streamclip/segments /var/run/streamclip"
            " /usr/local/bin /etc/streamclip\n"
            "cat > /etc/streamclip/agent.env <<'E'\n"
            + env_text
            + "E\n"
            "chmod 600 /etc/streamclip/agent.env\n"
            ". /etc/streamclip/agent.env\n"
            "C=0\n"
            'if [ "$MODE" = watch ]; then C=1; fi\n'
            "OK=0\n"
            "for _i in 1 2 3 4 5 6 7 8 9 10; do\n"
            '  if curl -fsSL --max-time 40 -H "X-Streamclip-Ingest-Secret: $HOOK" \\\n'
            '      "${EVENT_URL%/event}/boot-code?compact=$C" -o /tmp/bc.gz; then\n'
            "    OK=1\n"
            "    break\n"
            "  fi\n"
            "  sleep 4\n"
            "done\n"
            '[ "$OK" = 1 ]\n'
            "rm -f /usr/local/bin/a.py /usr/local/bin/onbox.py\n"
            "gzip -dc /tmp/bc.gz | awk '"
            'BEGIN{f=""} /^A$/{f="/usr/local/bin/a.py"; next} '
            '/^O$/{f="/usr/local/bin/onbox.py"; next} f{print > f}'
            "'\n"
            "rm -f /tmp/bc.gz\n"
            "test -s /usr/local/bin/a.py\n"
            "test -s /usr/local/bin/onbox.py\n"
            "chmod 700 /usr/local/bin/a.py"
            " /usr/local/bin/onbox.py\n"
            + bootstrap
            + "dnf install -y awscli python3 python3-pip || true\n"
            "python3 -m pip install --ignore-installed 'boto3>=1.34' || true\n"
            + "command -v ffmpeg>/dev/null||{ F=$(mktemp -d);"
            " curl -fsSL https://johnvansickle.com/ffmpeg/releases/"
            "ffmpeg-release-arm64-static.tar.xz -o$F/t;"
            " tar -xJf$F/t -C$F;"
            " install -m755 $F/ffmpeg-*-arm64-static/ffmpeg /usr/local/bin/ffmpeg;"
            " install -m755 $F/ffmpeg-*-arm64-static/ffprobe /usr/local/bin/ffprobe||:;"
            " rm -rf $F;}\n"
            "systemctl enable --now streamclip-agent || true\n"
            + watch_boot
        )

    def boot_bundle_gzip(self, *, compact: bool) -> bytes:
        """Agent and on-box analyzer, fetched by the spot after launch.

        EC2 rejects user-data once the gzip exceeds 16 KiB. These sources are
        the part that overflowed, so they travel over HTTPS instead.
        """
        agent = self._packed_agent_source(compact=compact)
        onbox = self._packed_onbox_source()
        parts = {"agent": agent, "onbox": onbox}
        for label, marker in (("agent", "A"), ("onbox", "O")):
            body = parts[label]
            if not body.endswith("\n"):
                body += "\n"
                parts[label] = body
            if f"\n{marker}\n" in f"\n{body}\n":
                raise RuntimeError(f"{label} contains the boot-code marker")
        raw = ("A\n" + parts["agent"] + "O\n" + parts["onbox"]).encode()
        return gzip.compress(raw, compresslevel=9, mtime=0)

    def _user_data_gzip(
        self,
        *,
        mode: str = "watch",
        channel: str = "",
        watch_path: str = "",
        stream_url: str = "",
        rewind_url: str = "",
        platform: str = "twitch",
    ) -> bytes:
        """Gzip for cloud-init. Reject anything over the 16 KiB EC2 raw limit."""

        def _pack(rewind: str) -> bytes:
            raw = self._user_data_script(
                mode=mode,
                channel=channel,
                watch_path=watch_path,
                stream_url=stream_url,
                rewind_url=rewind,
                platform=platform,
            ).encode("utf-8")
            return gzip.compress(raw, compresslevel=9, mtime=0)

        packed = _pack(rewind_url)
        # Prefer rewind-from-start when it fits; otherwise fall back to live-only.
        if len(packed) > USER_DATA_GZIP_LIMIT and rewind_url:
            packed = _pack("")
        if len(packed) > USER_DATA_GZIP_LIMIT:
            raise RuntimeError(
                f"EC2 user-data is {len(packed)} bytes gzipped "
                f"(limit {USER_DATA_GZIP_LIMIT})"
            )
        return packed

    def _bootstrap_script(self, region: str, *, with_rewind: bool = True) -> str:
        """MediaMTX, segment loop, and systemd units. Runs inside user-data."""
        region_q = region.replace("'", "'\\''")
        # Former watch.ts seek/buffer path removed: it waited up to 8 minutes for
        # ~100MB then often produced <1MB cuts (gate polled every few seconds,
        # never posted event=segment) while the live RTMP republish was healthy.
        # Cuts now always read the local MediaMTX path (same feed as HLS).
        _ = with_rewind
        watch_pull = ""
        return f"""MTX_VER=1.12.3
curl -fsSL "https://github.com/bluenviron/mediamtx/releases/download/v${{MTX_VER}}/mediamtx_v${{MTX_VER}}_linux_arm64.tar.gz" \\
  | tar -xz -C /usr/local/bin mediamtx
chmod +x /usr/local/bin/mediamtx
cat > /usr/local/bin/seg <<'AGENT'
#!/bin/bash
set -uo pipefail
PATH_NAME="$1"
SAFE=$(echo "$PATH_NAME" | tr '/:' '__')
PIDFILE="/var/run/streamclip/seg_${{SAFE}}.pid"
SEQFILE="/var/run/streamclip/seg_${{SAFE}}.seq"
LOCKFILE="/var/run/streamclip/seg_${{SAFE}}.lock"
SESSIONFILE="/var/run/streamclip/seg_${{SAFE}}.session"
LOG="/var/log/streamclip-segment.log"
MIN_BYTES=1000000
if [ -f "$PIDFILE" ]; then
  OLD_PID=$(cat "$PIDFILE" 2>/dev/null || true)
  if [ -n "$OLD_PID" ] && kill -0 "$OLD_PID" 2>/dev/null; then
    OLD_CMD=$(tr '\\0' ' ' < "/proc/$OLD_PID/cmdline" 2>/dev/null || true)
    if echo "$OLD_CMD" | grep -q '/usr/local/bin/seg' \\
      && echo "$OLD_CMD" | grep -Fq -- "$PATH_NAME"; then
      exit 0
    fi
    kill "$OLD_PID" 2>/dev/null || true
  fi
  rm -f "$PIDFILE"
fi
echo $$ > "$PIDFILE"
printf '%s\\n' "$PATH_NAME" > "/var/run/streamclip/seg_${{SAFE}}.path" || true
SEQ=0
[ -f "$SEQFILE" ] && SEQ=$(cat "$SEQFILE" 2>/dev/null || echo 0)
trap 'rm -f "$PIDFILE"' EXIT
[ -f /etc/streamclip/agent.env ] && . /etc/streamclip/agent.env
while true; do
  GATE_URL="${{EVENT_URL%/event}}/segment-gate"
  GATE=""
  for _try in 1 2 3; do
    GATE=$(curl -fsS --max-time 15 -G -H "X-Streamclip-Ingest-Secret: $HOOK" \\
      --data-urlencode "path=$PATH_NAME" "$GATE_URL" || true)
    [ -n "$GATE" ] && break
    sleep 2
  done
  STOP=$(printf '%s' "$GATE" | sed -n 's/.*"stop"[[:space:]]*:[[:space:]]*\\(true\\|false\\).*/\\1/p')
  RECORD_S=$(printf '%s' "$GATE" | sed -n 's/.*"record_seconds"[[:space:]]*:[[:space:]]*\\([0-9][0-9]*\\).*/\\1/p')
  NEXT_SEQ=$(printf '%s' "$GATE" | sed -n 's/.*"next_sequence"[[:space:]]*:[[:space:]]*\\([0-9][0-9]*\\).*/\\1/p')
  if [ "$STOP" != "false" ] || [ -z "$RECORD_S" ] || [ "$RECORD_S" -le 0 ]; then
    sleep 30
    continue
  fi
  # Mid-session relaunch must not reuse already-billed seg_000N keys.
  if [ -n "$NEXT_SEQ" ] && [ "$NEXT_SEQ" -gt "$SEQ" ]; then
    SEQ=$NEXT_SEQ
    echo "$SEQ" > "$SEQFILE" || true
  fi
  LIVE_ID=$(cat "$SESSIONFILE" 2>/dev/null | tr -d '[:space:]' || true)
  [ -n "$LIVE_ID" ] || LIVE_ID="$SAFE"
  PART="/var/lib/streamclip/segments/${{SAFE}}_$(printf %04d "$SEQ").partial.mp4"
  OUT="/var/lib/streamclip/segments/${{SAFE}}_$(printf %04d "$SEQ").mp4"
  ANALYZE="/var/lib/streamclip/segments/analyze_${{SAFE}}_$(printf %04d "$SEQ").mp4"
  rm -f "$PART" "$OUT" "$ANALYZE" "$PART.fifo"
  INPUT="rtmp://127.0.0.1:1935/${{PATH_NAME}}"
  STARTED_AT=$(date +%s)
  SEEK=""; RWT="-rw_timeout 20000000"
{watch_pull}  ffmpeg -hide_banner -loglevel warning -y -threads 1 $RWT -fflags +genpts+discardcorrupt \\
      $SEEK -i "$INPUT" -t "$RECORD_S" -map "0:v:0" -map "0:a:0?" -c copy \\
      -avoid_negative_ts make_zero -f mp4 -movflags frag_keyframe+empty_moov+default_base_moof \\
      "$PART" >>"$LOG" 2>&1 &
  FF_PID=$!
  LAST_SIZE=0; STALL=0; STARTED=$SECONDS; LIMIT_S=$((RECORD_S + 45))
  while kill -0 "$FF_PID" 2>/dev/null; do
    sleep 2
    SIZE_NOW=0
    [ -f "$PART" ] && SIZE_NOW=$(stat -c%s "$PART" 2>/dev/null || echo 0)
    if [ "$SIZE_NOW" -gt "$LAST_SIZE" ]; then LAST_SIZE=$SIZE_NOW; STALL=0; else STALL=$((STALL + 2)); fi
    ELAPSED=$((SECONDS - STARTED))
    MAX_STALL=15; [ "$LAST_SIZE" -eq 0 ] && MAX_STALL=20
    if [ "$STALL" -ge "$MAX_STALL" ] || [ "$ELAPSED" -ge "$LIMIT_S" ]; then
      [ "$STALL" -ge "$MAX_STALL" ] && curl -fsS --max-time 8 -X POST -H "Content-Type: application/json" \\
          -H "X-Streamclip-Ingest-Secret: $HOOK" \\
          -d "{{\\"event\\":\\"tick\\",\\"path\\":\\"${{PATH_NAME}}\\",\\"protocol\\":\\"rtmp\\",\\"processed_ms\\":1}}" \\
          "$EVENT_URL" >/dev/null 2>&1 || true
      kill -TERM "$FF_PID" 2>/dev/null || true
      sleep 1
      kill -KILL "$FF_PID" 2>/dev/null || true
      break
    fi
  done
  wait "$FF_PID" 2>/dev/null || true
  if [ -f "$PART" ]; then
    if timeout 60 ffmpeg -y -loglevel error -fflags +genpts -i "$PART" \\
        -map "0:v:0" -map "0:a:0?" -c copy \\
        -avoid_negative_ts make_zero -movflags +faststart "$OUT" >>"$LOG" 2>&1; then
      rm -f "$PART"
    else
      mv -f "$PART" "$OUT" 2>/dev/null || OUT=""
    fi
  else
    OUT=""
  fi
  SIZE=0
  [ -n "$OUT" ] && [ -f "$OUT" ] && SIZE=$(stat -c%s "$OUT" 2>/dev/null || stat -f%z "$OUT" 2>/dev/null || echo 0)
  if [ "$SIZE" -ge "$MIN_BYTES" ]; then
    KEY="tmp/lives/${{LIVE_ID}}/seg_$(printf %04d "$SEQ").mp4"
    exec 200>"$LOCKFILE"; flock -x 200
    UPLOADED=1
    if [ -n "${{S3_BUCKET:-}}" ]; then
      UPLOADED=0
      for _n in 1 2 3; do
        aws s3 cp "$OUT" "s3://${{S3_BUCKET}}/${{KEY}}" --region "${{AWS_REGION:-eu-north-1}}" --only-show-errors && UPLOADED=1 && break
        sleep 2
      done
    fi
    ELAPSED_S=$(($(date +%s)-STARTED_AT)); [ $ELAPSED_S -lt 1 ]&&ELAPSED_S=1; [ $ELAPSED_S -gt $RECORD_S ]&&ELAPSED_S=$RECORD_S
    ACK=""
    [ "$UPLOADED" = 1 ] && ACK=$(curl -fsS --max-time 20 -X POST -H "Content-Type: application/json" \\
      -H "X-Streamclip-Ingest-Secret: $HOOK" \\
      -d "{{\\"event\\":\\"segment\\",\\"path\\":\\"${{PATH_NAME}}\\",\\"protocol\\":\\"rtmp\\",\\"storage_key\\":\\"${{KEY}}\\",\\"sequence\\":${{SEQ}},\\"size_bytes\\":${{SIZE}},\\"processed_ms\\":$((ELAPSED_S * 1000))}}" \\
      "$EVENT_URL" || true)
    if printf '%s' "$ACK" | grep -q 'quota_exhausted'; then
      rm -f "$OUT" "$PART" "$ANALYZE"; flock -u 200; exec 200>&-; continue
    fi
    mv -f "$OUT" "$ANALYZE"
    for _n in 1 2 3; do
      curl -fsS --max-time 10 -X POST -H "Content-Type: application/json" \\
        -d "{{\\"video_path\\":\\"${{ANALYZE}}\\",\\"stream_session_id\\":\\"${{LIVE_ID}}\\",\\"sequence\\":${{SEQ}},\\"storage_key\\":\\"${{KEY}}\\",\\"size_bytes\\":${{SIZE}},\\"started_at\\":$STARTED_AT}}" \\
        "http://127.0.0.1:8080/analyze" && break
      sleep 2
    done
    SEQ=$((SEQ + 1)); echo "$SEQ" > "$SEQFILE" || true
    flock -u 200; exec 200>&-; rm -f "$PART"
  else
    rm -f "$OUT" "$PART" "$ANALYZE"; sleep 2; continue
  fi
done
AGENT
chmod +x /usr/local/bin/seg
cat > /usr/local/bin/on <<'ONREADY'
#!/bin/bash
PATH_NAME="$1"
SAFE=$(echo "$PATH_NAME" | tr '/:' '__')
mkdir -p /var/run/streamclip /var/lib/streamclip/segments
[ -f /etc/streamclip/agent.env ] && . /etc/streamclip/agent.env
RESP=$(curl -fsS -X POST -H "Content-Type: application/json" \\
  -H "X-Streamclip-Ingest-Secret: $HOOK" \\
  -d "{{\\"event\\":\\"publisher_ready\\",\\"path\\":\\"$PATH_NAME\\",\\"protocol\\":\\"rtmp\\"}}" \\
  "$EVENT_URL" || true)
SESSION_ID=$(printf '%s' "$RESP" | python3 -c 'import sys,json;print(json.load(sys.stdin).get("stream_session_id")or"")' 2>/dev/null||true)
printf '%s\\n' "$PATH_NAME" > "/var/run/streamclip/seg_${{SAFE}}.path" || true
if [ -n "$SESSION_ID" ]; then
  PREV=$(cat "/var/run/streamclip/seg_${{SAFE}}.session" 2>/dev/null | tr -d '[:space:]' || true)
  echo "$SESSION_ID" > "/var/run/streamclip/seg_${{SAFE}}.session"
  if [ "$PREV" != "$SESSION_ID" ]; then
    echo 0 > "/var/run/streamclip/seg_${{SAFE}}.seq"
  fi
fi
if ! curl -fsS -X POST -H "Content-Type: application/json" \\
    -d "{{\\"path\\":\\"$PATH_NAME\\"}}" \\
    "http://127.0.0.1:8080/start"; then
  nohup /usr/local/bin/seg "$PATH_NAME" >>/var/log/streamclip-segment.log 2>&1 &
fi
ONREADY
chmod +x /usr/local/bin/on

cat > /usr/local/bin/off <<'OFFREADY'
#!/bin/bash
PATH_NAME="$1"
[ -f /etc/streamclip/agent.env ] && . /etc/streamclip/agent.env
curl -fsS -X POST -H "Content-Type: application/json" \\
  -H "X-Streamclip-Ingest-Secret: $HOOK" \\
  -d "{{\\"event\\":\\"publisher_disconnect\\",\\"path\\":\\"$PATH_NAME\\",\\"protocol\\":\\"rtmp\\"}}" \\
  "$EVENT_URL" || true
curl -fsS -X POST -H "Content-Type: application/json" \\
  -d "{{\\"path\\":\\"$PATH_NAME\\"}}" \\
  "http://127.0.0.1:8080/stop" || true
OFFREADY
chmod +x /usr/local/bin/off
cat > /etc/mediamtx/mediamtx.yml <<'YAML'
rtmp: yes
rtmpAddress: :1935
hls: yes
hlsAddress: 127.0.0.1:8888
hlsAlwaysRemux: yes
authMethod: http
authHTTPAddress: AUTH_HTTP_ADDRESS_PLACEHOLDER
pathDefaults:
  record: no
  runOnReady: /usr/local/bin/on $MTX_PATH
  runOnNotReady: /usr/local/bin/off $MTX_PATH
paths:
  all_others:
YAML
python3 - <<'PY'
import os, shlex
from pathlib import Path
env = {{}}
for line in Path("/etc/streamclip/agent.env").read_text().splitlines():
    if not line or line.startswith("#") or "=" not in line: continue
    k, _, raw = line.partition("=")
    env[k] = shlex.split(raw, posix=True)[0] if raw else ""
p = Path("/etc/mediamtx/mediamtx.yml")
p.write_text(p.read_text().replace("AUTH_HTTP_ADDRESS_PLACEHOLDER", env.get("AUTH_HTTP_ADDRESS", "")))
os.chmod(p, 0o600)
os.chmod("/etc/streamclip/agent.env", 0o600)
PY
cat > /etc/systemd/system/streamclip-agent.service <<'UNIT'
[Unit]
After=network.target
[Service]
EnvironmentFile=-/etc/streamclip/agent.env
Environment=AWS_DEFAULT_REGION={region_q}
ExecStart=/usr/bin/python3 /usr/local/bin/a.py
Restart=always
RestartSec=2
[Install]
WantedBy=multi-user.target
UNIT
cat > /etc/systemd/system/mediamtx.service <<'UNIT'
[Unit]
After=network.target
[Service]
ExecStart=/usr/local/bin/mediamtx /etc/mediamtx/mediamtx.yml
Restart=always
RestartSec=3
Environment=AWS_DEFAULT_REGION={region_q}
[Install]
WantedBy=multi-user.target
UNIT
systemctl daemon-reload
systemctl enable --now mediamtx
"""


    async def launch(
        self,
        *,
        organization_id: uuid.UUID,
        node_name: str,
        mode: str = "watch",
        channel: str = "",
        watch_path: str = "",
        stream_url: str = "",
        rewind_url: str = "",
        platform: str = "twitch",
    ) -> LaunchResult:
        settings = self._settings
        if not settings.ingest_launcher_configured:
            raise RuntimeError("Ingest EC2 launcher is not configured")

        def _run() -> LaunchResult:
            client = self._client(max_attempts=1)
            # Pass gzip bytes. botocore base64-encodes UserData itself
            # (handlers.base64_encode_user_data). Encoding here as well makes
            # the API value exceed the 25600-byte encoded limit. Decoded gzip
            # must stay <= 16384. Hook and ASR keys stay in this payload,
            # not in the media bucket (every spot can read tmp/*).
            user_data_gz = self._user_data_gzip(
                mode=mode,
                channel=channel,
                watch_path=watch_path,
                stream_url=stream_url,
                rewind_url=rewind_url,
                platform=platform,
            )
            kwargs: dict = {
                "ImageId": settings.ingest_ec2_ami_id,
                "InstanceType": settings.ingest_ec2_instance_type or "t4g.medium",
                "MinCount": 1,
                "MaxCount": 1,
                "SubnetId": settings.ingest_ec2_subnet_id,
                "SecurityGroupIds": [settings.ingest_ec2_security_group_id],
                "UserData": user_data_gz,
                "MetadataOptions": {
                    "HttpTokens": "required",
                    "HttpEndpoint": "enabled",
                    "HttpPutResponseHopLimit": 1,
                },
                "InstanceMarketOptions": {
                    "MarketType": "spot",
                    "SpotOptions": {"InstanceInterruptionBehavior": "terminate"},
                },
                "NetworkInterfaces": [
                    {
                        "DeviceIndex": 0,
                        "SubnetId": settings.ingest_ec2_subnet_id,
                        "Groups": [settings.ingest_ec2_security_group_id],
                        "AssociatePublicIpAddress": True,
                    }
                ],
                "TagSpecifications": [
                    {
                        "ResourceType": "instance",
                        "Tags": [
                            {"Key": "Name", "Value": node_name},
                            {"Key": "Role", "Value": "ingest"},
                            {"Key": "OrganizationId", "Value": str(organization_id)},
                        ],
                    }
                ],
            }
            # NetworkInterfaces and top-level SubnetId/SG conflict — drop top-level.
            kwargs.pop("SubnetId", None)
            kwargs.pop("SecurityGroupIds", None)
            if settings.ingest_ec2_instance_profile:
                kwargs["IamInstanceProfile"] = {"Name": settings.ingest_ec2_instance_profile}
            response = self._run_instances_with_failover(client, kwargs)
            instance = response["Instances"][0]
            instance_id = instance["InstanceId"]
            waiter = client.get_waiter("instance_running")
            waiter.wait(InstanceIds=[instance_id])
            # Public IP can lag a few seconds after running.
            public_ip = None
            for _ in range(12):
                desc = client.describe_instances(InstanceIds=[instance_id])
                public_ip = desc["Reservations"][0]["Instances"][0].get("PublicIpAddress")
                if public_ip:
                    break
                time.sleep(2)
            if not public_ip:
                client.terminate_instances(InstanceIds=[instance_id])
                raise RuntimeError(f"Instance {instance_id} has no public IP")
            return LaunchResult(instance_id=instance_id, public_hostname=public_ip)

        return await asyncio.to_thread(_run)

    def _candidate_subnets(self, client, primary: str) -> list[str]:
        """Public subnets in eu-north-1a, eu-north-1b and eu-north-1c.

        The configured subnet is tried first. The other two zones follow, so a
        full AZ does not keep the live in that zone.
        """
        try:
            described = client.describe_subnets(SubnetIds=[primary])["Subnets"][0]
            vpc_id = described["VpcId"]
            found = client.describe_subnets(
                Filters=[
                    {"Name": "vpc-id", "Values": [vpc_id]},
                    {"Name": "map-public-ip-on-launch", "Values": ["true"]},
                ]
            )["Subnets"]
        except Exception as exc:  # noqa: BLE001 — fall back to the configured subnet
            log.warning("ingest_subnet_lookup_failed", error=str(exc)[:200])
            return [primary]
        rest = [
            row["SubnetId"]
            for row in sorted(found, key=lambda row: row.get("AvailabilityZone") or "")
            if row["SubnetId"] != primary
        ]
        return [primary, *rest]

    @staticmethod
    def _spot_instance_types(primary: str) -> list[str]:
        types = [primary or "t4g.medium"]
        for name in _SPOT_TYPE_FALLBACKS:
            if name not in types:
                types.append(name)
        return types

    @staticmethod
    def _cpu_credits(instance_type: str) -> dict[str, str] | None:
        """T instances default to unlimited, which can cost more than a larger spot.

        Standard spends banked credits and then throttles instead of billing surplus.
        """
        family = (instance_type or "").split(".", 1)[0]
        if family in {"t2", "t3", "t3a", "t4g"}:
            return {"CpuCredits": "standard"}
        return None

    def _run_instances_with_failover(self, client, kwargs: dict) -> dict:
        """Spot only, across AZs and Graviton types. No on-demand fallback."""
        from botocore.exceptions import ClientError

        primary = kwargs["NetworkInterfaces"][0]["SubnetId"]
        subnets = self._candidate_subnets(client, primary)
        types = self._spot_instance_types(str(kwargs.get("InstanceType") or "t4g.medium"))
        capacity_codes = {
            "InsufficientInstanceCapacity",
            "InsufficientFreeAddressesInSubnet",
            "MaxSpotInstanceCountExceeded",
            "SpotMaxPriceTooLow",
            "Unsupported",
        }
        last_error: Exception | None = None
        for instance_type in types:
            for subnet_id in subnets:
                params = {
                    **kwargs,
                    "InstanceType": instance_type,
                    "NetworkInterfaces": [
                        {**kwargs["NetworkInterfaces"][0], "SubnetId": subnet_id}
                    ],
                    "InstanceMarketOptions": {
                        "MarketType": "spot",
                        "SpotOptions": {"InstanceInterruptionBehavior": "terminate"},
                    },
                }
                credits = self._cpu_credits(instance_type)
                if credits is not None:
                    params["CreditSpecification"] = credits
                else:
                    params.pop("CreditSpecification", None)
                try:
                    response = client.run_instances(**params)
                except ClientError as exc:
                    code = exc.response.get("Error", {}).get("Code", "")
                    if code not in capacity_codes:
                        raise
                    last_error = exc
                    log.warning(
                        "ingest_spot_capacity_retry",
                        subnet_id=subnet_id,
                        instance_type=instance_type,
                        spot=True,
                        code=code,
                    )
                    continue
                log.info(
                    "ingest_instance_launched",
                    subnet_id=subnet_id,
                    instance_type=instance_type,
                    spot=True,
                    instance_id=response["Instances"][0]["InstanceId"],
                )
                return response
        if last_error is not None:
            raise last_error
        raise RuntimeError("No subnet available for the ingest instance")

    async def terminate(self, *, instance_id: str) -> None:
        def _run() -> None:
            self._client().terminate_instances(InstanceIds=[instance_id])

        await asyncio.to_thread(_run)
        log.info("ingest_spot_terminated", instance_id=instance_id)

    async def describe_instance(self, *, instance_id: str) -> InstanceView:
        """Ask EC2 whether this spot still exists. A DB row is not enough."""

        def _run() -> InstanceView:
            from botocore.exceptions import ClientError

            try:
                described = self._client().describe_instances(InstanceIds=[instance_id])
            except ClientError as exc:
                code = exc.response.get("Error", {}).get("Code", "")
                if code in {"InvalidInstanceID.NotFound", "InvalidInstanceID.Malformed"}:
                    return InstanceView(state="missing", public_hostname=None)
                raise
            reservations = described.get("Reservations") or []
            if not reservations or not reservations[0].get("Instances"):
                return InstanceView(state="missing", public_hostname=None)
            instance = reservations[0]["Instances"][0]
            state = (instance.get("State") or {}).get("Name") or "unknown"
            return InstanceView(
                state=state,
                public_hostname=instance.get("PublicIpAddress"),
            )

        return await asyncio.to_thread(_run)


_FAKE = FakeSpotLauncher()


def get_launcher(settings: Settings) -> SpotLauncher:
    """AWS launcher when configured; unique fake hosts in test/local only."""
    if settings.environment == "test":
        return _FAKE
    if settings.ingest_launcher_configured:
        return AwsSpotLauncher(settings)
    if settings.environment == "local":
        return _FAKE
    raise RuntimeError(
        "Ingest EC2 launcher is not configured "
        "(INGEST_EC2_AMI_ID / SUBNET / SECURITY_GROUP required)"
    )
