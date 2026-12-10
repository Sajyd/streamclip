"""One shared faster-whisper spot for every live.

The instance starts when the first live on the platform opens and keeps
serving until none remain. Fifteen minutes after the last media it is stopped,
not terminated, so the GPU drivers and the model stay on the volume and the
next live is a start, not a cold install. An open session with no recent
media does not keep it up. Spot only: persistent request, stop on
interruption, no on-demand fallback.

Stockholm is tried first, on the ingest VPC, and the analysis spots post audio
to that private IP. When no EU-north GPU is free, the same spot types are
tried in the other EU regions (default VPC). Those boxes are reached on their
public IP. Port 8081 is open there because the security group cannot see the
Stockholm ingest group; transcribe still requires the hook secret.
"""

from __future__ import annotations

import gzip
import shlex
from datetime import UTC, datetime, timedelta
from typing import Any

import structlog
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.config import Settings
from app.core.ids import uuid7
from app.models.enums import IngestNodeKind, IngestNodeStatus
from app.models.media import IngestNode

log = structlog.get_logger(__name__)

ASR_NODE_NAME = "asr-shared"
ASR_PORT = 8081
# No media for 15 minutes: stop the spot. The root disk keeps the weights.
ASR_IDLE_SECONDS = 15 * 60
ASR_START_ATTEMPTS = 3
# A burst of 3 failures pauses briefly, then the next live segment tries again.
ASR_RETRY_COOLDOWN_SECONDS = 90
# Smaller, widely stocked GPUs. Used only after g6f.large misses every subnet.
ASR_FALLBACK_INSTANCE_TYPES = ("g4dn.xlarge", "g4dn.2xlarge", "g5.xlarge", "g6.xlarge")
# Home region first, then the rest of the EU. Stockholm is not the only option.
ASR_EU_REGIONS = (
    "eu-north-1",
    "eu-central-1",
    "eu-west-1",
    "eu-west-2",
    "eu-west-3",
    "eu-south-1",
    "eu-south-2",
    "eu-central-2",
)
_AMI_CACHE: dict[str, str] | None = None
_LAST_LAUNCH_ERROR = ""
_LAST_INSTANCE_TYPE = ""
_LAST_REGION = ""


def _hook(settings: Settings) -> str:
    secret = settings.ingest_hook_secret
    return secret.get_secret_value() if secret is not None else ""


def _report_url(settings: Settings) -> str:
    """Where the speech box posts its log. Derived from the ingest event hook."""
    event = (getattr(settings, "ingest_api_event_url", None) or "").strip().rstrip("/")
    if event.endswith("/event"):
        return event[: -len("event")] + "asr-status"
    return ""


def _asr_server_source() -> str:
    return '''import hmac
import json
import os
import subprocess
import sys
import tempfile
import threading
import time
import urllib.request
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

from faster_whisper import WhisperModel

HOOK = os.environ.get("HOOK") or ""
MODEL = os.environ.get("ASR_MODEL") or "Systran/faster-whisper-large-v3-turbo"
HOME = os.environ.get("HF_HOME") or "/var/lib/streamclip/hf"
REPORT = os.environ.get("REPORT") or ""
BUCKET = os.environ.get("S3_BUCKET") or ""
_lock = threading.Lock()
_ready = threading.Event()
_model = None
_phase = "booting"
_progress = 0
_detail = "boot"
_fatal = False
_lines = []
_posted = 0.0


def _push():
    if not REPORT:
        return
    body = json.dumps(
        {
            "phase": _phase,
            "progress": _progress,
            "detail": _detail,
            "fatal": _fatal,
            "lines": _lines[-60:],
        }
    ).encode()
    req = urllib.request.Request(REPORT, data=body, method="POST")
    req.add_header("Content-Type", "application/json")
    req.add_header("X-Streamclip-Ingest-Secret", HOOK)
    try:
        urllib.request.urlopen(req, timeout=4).read()  # noqa: S310
    except Exception as exc:  # noqa: BLE001
        sys.stderr.write("report " + str(exc)[:160] + "\\n")


def _note(msg):
    global _posted
    line = time.strftime("%H:%M:%S") + " " + str(msg).replace("\\n", " ")[:220]
    _lines.append(line)
    del _lines[:-60]
    sys.stderr.write(line + "\\n")
    sys.stderr.flush()
    now = time.time()
    if _fatal or now - _posted >= 2:
        _posted = now
        _push()


def _set(phase, progress, detail):
    global _phase, _progress, _detail
    _phase = phase
    _progress = int(progress)
    _detail = str(detail).replace("\\n", " ")[:200]
    _note(phase + " " + str(_progress) + " " + _detail)


def _fail(exc):
    global _fatal
    _fatal = True
    _set("error", _progress, exc)
    _push()
    # os._exit ends the process from this thread. shutdown stops the instance
    # so systemd cannot leave it up answering 503 forever.
    os.system("shutdown -h now >/dev/null 2>&1 || true")
    os._exit(0)


class _Bar:
    """Download meter. snapshot_download drives this instead of a silent tqdm."""

    def __init__(self, *args, **kwargs):
        self.total = int(kwargs.get("total") or 0)
        self.n = 0

    def update(self, n=1):
        self.n += int(n)
        if self.total:
            _set("downloading", min(99, int(100 * self.n / self.total)), "weights")

    def __enter__(self):
        return self

    def __exit__(self, *args):
        return False

    def close(self):
        return None

    def set_description(self, *args, **kwargs):
        return None

    def set_postfix(self, *args, **kwargs):
        return None


def _sync_up():
    if not BUCKET:
        return
    _note("cache upload s3")
    subprocess.call(
        ["aws", "s3", "sync", HOME, "s3://" + BUCKET + "/tmp/asr-model/", "--only-show-errors"],
        timeout=900,
    )


def _load():
    global _model
    try:
        mark = os.path.join(HOME, ".ready")
        if os.path.isfile(mark):
            os.environ["HF_HUB_OFFLINE"] = "1"
            _set("loading", 100, "weights cached")
        else:
            _set("downloading", 0, MODEL)
            from huggingface_hub import snapshot_download

            snapshot_download(MODEL, tqdm_class=_Bar)
            _set("loading", 0, "cuda")
        _model = WhisperModel(
            MODEL, device="cuda", compute_type="int8", cpu_threads=2, num_workers=1
        )
        with open(mark, "w") as handle:
            handle.write("ok\\n")
        _ready.set()
        _set("ready", 100, "ready")
        threading.Thread(target=_sync_up, daemon=True).start()
    except Exception as exc:  # noqa: BLE001
        _fail(exc)


threading.Thread(target=_load, daemon=True).start()


def _decode(path, vad):
    segments, _info = _model.transcribe(
        path,
        word_timestamps=True,
        vad_filter=vad,
        beam_size=1,
        condition_on_previous_text=False,
    )
    return _words(segments)


def _words(segments):
    words = []
    texts = []
    for seg in segments:
        texts.append(seg.text or "")
        for word in seg.words or []:
            text = (word.word or "").strip()
            if not text:
                continue
            start = int(float(word.start) * 1000)
            end = int(float(word.end) * 1000)
            words.append(
                {"text": text, "start_ms": start, "end_ms": max(start + 1, end)}
            )
    text = " ".join(part.strip() for part in texts).strip()
    return text, words


class Handler(BaseHTTPRequestHandler):
    protocol_version = "HTTP/1.1"

    def _send(self, code, payload):
        body = json.dumps(payload).encode()
        self.send_response(code)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def _allowed(self):
        got = self.headers.get("X-Streamclip-Ingest-Secret") or ""
        if not HOOK or not got or not hmac.compare_digest(got, HOOK):
            self._send(401, {"error": "unauthenticated"})
            return False
        return True

    def do_GET(self):
        if self.path.split("?", 1)[0] != "/health":
            self._send(404, {})
            return
        ready = _ready.is_set()
        self._send(
            200 if ready else 503,
            {
                "ok": ready,
                "phase": _phase,
                "progress": _progress,
                "detail": _detail,
                "log": _lines[-20:],
            },
        )

    def do_POST(self):
        if self.path.split("?", 1)[0] != "/transcribe":
            self._send(404, {})
            return
        if not _ready.is_set():
            self._send(503, {"error": "starting"})
            return
        if not self._allowed():
            return
        length = int(self.headers.get("Content-Length") or "0")
        if length <= 0 or length > 20000000:
            self._send(400, {"error": "bad_audio"})
            return
        audio = self.rfile.read(length)
        path = ""
        with _lock:
            handle = tempfile.NamedTemporaryFile(suffix=".wav", delete=False)
            path = handle.name
            try:
                handle.write(audio)
                handle.close()
                text, words = _decode(path, True)
                if not words:
                    text, words = _decode(path, False)
            finally:
                if path:
                    try:
                        os.unlink(path)
                    except OSError:
                        pass
        self._send(200, {"text": text, "words": words})

    def log_message(self, fmt, *args):
        return


if __name__ == "__main__":
    ThreadingHTTPServer(("0.0.0.0", 8081), Handler).serve_forever()
'''


def _user_data_script(settings: Settings) -> str:
    """Boot script. The hook stays in this payload, never in the media bucket."""
    hook = _hook(settings)
    model = (settings.asr_model or "Systran/faster-whisper-large-v3-turbo").strip()
    report = _report_url(settings)
    bucket = (getattr(settings, "s3_bucket", None) or "").strip()
    if any("\n" in item for item in (hook, model, report, bucket)):
        raise RuntimeError("ASR boot env contains a newline")
    env = (
        f"HOOK={shlex.quote(hook)}\n"
        f"ASR_MODEL={shlex.quote(model)}\n"
        f"REPORT={shlex.quote(report)}\n"
        f"S3_BUCKET={shlex.quote(bucket)}\n"
    )
    server = _asr_server_source()
    if "\nSTREAMCLIP_ASR_PY\n" in f"\n{server}\n":
        raise RuntimeError("ASR server contains the user-data end marker")
    return (
        "#!/bin/bash\n"
        "set -eo pipefail\n"
        "umask 077\n"
        "mkdir -p /var/lib/streamclip /usr/local/bin /etc/streamclip\n"
        "cat > /etc/streamclip/asr.env <<'STREAMCLIP_ASR_ENV'\n" + env + "STREAMCLIP_ASR_ENV\n"
        "chmod 600 /etc/streamclip/asr.env\n"
        "cat > /usr/local/bin/streamclip-asr.py <<'STREAMCLIP_ASR_PY'\n"
        + server
        + "STREAMCLIP_ASR_PY\n"
        "cat > /usr/local/bin/streamclip-asr-boot <<'STREAMCLIP_ASR_BOOT'\n"
        "#!/bin/bash\n"
        "set -euo pipefail\n"
        ". /etc/streamclip/asr.env\n"
        "export HF_HOME=/var/lib/streamclip/hf\n"
        "export HF_HUB_DISABLE_TELEMETRY=1\n"
        'mkdir -p "$HF_HOME"\n'
        'if [ -n "${S3_BUCKET:-}" ] && [ ! -f "$HF_HOME/.ready" ]; then\n'
        '  aws s3 sync "s3://${S3_BUCKET}/tmp/asr-model/" "$HF_HOME/"'
        " --only-show-errors || true\n"
        "fi\n"
        "if ! nvidia-smi >/dev/null 2>&1; then\n"
        "  dnf install -y nvidia-release >/dev/null 2>&1 || true\n"
        "  dnf install -y nvidia-driver >/dev/null 2>&1"
        " || dnf install -y nvidia-open >/dev/null 2>&1 || true\n"
        "fi\n"
        "if ! nvidia-smi >/dev/null 2>&1; then\n"
        "  if [ ! -f /var/lib/streamclip/asr-rebooted ]; then\n"
        "    touch /var/lib/streamclip/asr-rebooted\n"
        "    reboot\n"
        "    exit 0\n"
        "  fi\n"
        "  shutdown -h now || true\n"
        "  exit 0\n"
        "fi\n"
        "python3 -c 'import faster_whisper' >/dev/null 2>&1"
        " || python3 -m pip install -q 'faster-whisper>=1.1.1'"
        " || shutdown -h now\n"
        "python3 /usr/local/bin/streamclip-asr.py || shutdown -h now || true\n"
        "STREAMCLIP_ASR_BOOT\n"
        "chmod 755 /usr/local/bin/streamclip-asr-boot\n"
        "cat > /etc/systemd/system/streamclip-asr.service <<'UNIT'\n"
        "[Unit]\n"
        "Description=STREAMCLIP shared Whisper\n"
        "After=network-online.target\n"
        "Wants=network-online.target\n"
        "[Service]\n"
        "Type=simple\n"
        "EnvironmentFile=/etc/streamclip/asr.env\n"
        "ExecStart=/usr/local/bin/streamclip-asr-boot\n"
        "Restart=no\n"
        "[Install]\n"
        "WantedBy=multi-user.target\n"
        "UNIT\n"
        "systemctl daemon-reload\n"
        "systemctl enable --now streamclip-asr\n"
    )


def user_data_gzip(settings: Settings) -> bytes:
    """Gzip for cloud-init. Decoded user-data must be <= 16384 bytes."""
    packed = gzip.compress(_user_data_script(settings).encode("utf-8"), compresslevel=9, mtime=0)
    if len(packed) > 16384:
        raise RuntimeError(f"ASR user-data is {len(packed)} bytes gzipped (limit 16384)")
    return packed


def _home_region(settings: Settings) -> str:
    return (settings.ingest_ec2_region or settings.s3_region or "eu-north-1").strip() or "eu-north-1"


def _stored_region(node: IngestNode | None, settings: Settings) -> str:
    home = _home_region(settings)
    if node is None:
        return home
    details = node.details if isinstance(node.details, dict) else {}
    stored = str(details.get("region") or node.region or "").strip()
    return stored or home


def _ec2(settings: Settings, region: str):
    from app.aws.session import boto3_session

    return boto3_session(settings).client("ec2", region_name=region)


def _client(settings: Settings):
    return _ec2(settings, _home_region(settings))


def _client_region(client) -> str:
    meta = getattr(client, "meta", None)
    return (getattr(meta, "region_name", None) or "").strip() or "unknown"


def _ami_id(client) -> str:
    """NVIDIA driver AMI when the region has one, otherwise plain Amazon Linux."""
    global _AMI_CACHE
    if not isinstance(_AMI_CACHE, dict):
        _AMI_CACHE = {}
    region = _client_region(client)
    cached = _AMI_CACHE.get(region)
    if cached:
        return cached
    filters = [
        (
            "Deep Learning Base OSS Nvidia Driver GPU AMI (Amazon Linux 2023)*",
            ["amazon"],
        ),
        ("al2023-ami-2023*-kernel-*-x86_64", ["amazon"]),
    ]
    for name, owners in filters:
        images = (
            client.describe_images(
                Owners=owners,
                Filters=[
                    {"Name": "name", "Values": [name]},
                    {"Name": "state", "Values": ["available"]},
                    {"Name": "architecture", "Values": ["x86_64"]},
                ],
            ).get("Images")
            or []
        )
        if images:
            images.sort(key=lambda row: row.get("CreationDate") or "", reverse=True)
            _AMI_CACHE[region] = images[0]["ImageId"]
            return _AMI_CACHE[region]
    raise RuntimeError("No x86_64 Amazon Linux AMI for the Whisper spot")


def _open_asr_port(client, security_group_id: str) -> None:
    """Let ingest spots reach :8081. Duplicate rules are the steady state."""
    from botocore.exceptions import ClientError

    try:
        client.authorize_security_group_ingress(
            GroupId=security_group_id,
            IpPermissions=[
                {
                    "IpProtocol": "tcp",
                    "FromPort": ASR_PORT,
                    "ToPort": ASR_PORT,
                    "UserIdGroupPairs": [
                        {
                            "GroupId": security_group_id,
                            "Description": "streamclip shared whisper",
                        }
                    ],
                }
            ],
        )
    except ClientError as exc:
        code = exc.response.get("Error", {}).get("Code", "")
        if code != "InvalidPermission.Duplicate":
            log.warning("asr_spot_ingress_failed", code=code)


def _open_asr_port_public(client, security_group_id: str) -> None:
    """Cross-region spots are not on the ingest VPC. The hook still guards transcribe."""
    from botocore.exceptions import ClientError

    try:
        client.authorize_security_group_ingress(
            GroupId=security_group_id,
            IpPermissions=[
                {
                    "IpProtocol": "tcp",
                    "FromPort": ASR_PORT,
                    "ToPort": ASR_PORT,
                    "IpRanges": [
                        {
                            "CidrIp": "0.0.0.0/0",
                            "Description": "ingest spots outside this region",
                        }
                    ],
                }
            ],
        )
    except ClientError as exc:
        code = exc.response.get("Error", {}).get("Code", "")
        if code != "InvalidPermission.Duplicate":
            log.warning("asr_spot_ingress_failed", code=code)


def _public_network(client) -> tuple[list[str], str]:
    """Default-VPC public subnets and a security group in a region we do not own."""
    from botocore.exceptions import ClientError

    vpcs = (
        client.describe_vpcs(Filters=[{"Name": "isDefault", "Values": ["true"]}]).get("Vpcs")
        or []
    )
    if not vpcs:
        return [], ""
    vpc_id = vpcs[0]["VpcId"]
    subnets = (
        client.describe_subnets(Filters=[{"Name": "vpc-id", "Values": [vpc_id]}]).get("Subnets")
        or []
    )
    ids = [
        row["SubnetId"]
        for row in sorted(subnets, key=lambda row: row.get("AvailabilityZone") or "")
        if row.get("SubnetId")
    ]
    name = "streamclip-asr"
    groups = (
        client.describe_security_groups(
            Filters=[
                {"Name": "vpc-id", "Values": [vpc_id]},
                {"Name": "group-name", "Values": [name]},
            ]
        ).get("SecurityGroups")
        or []
    )
    if groups:
        sg = groups[0]["GroupId"]
    else:
        try:
            created = client.create_security_group(
                GroupName=name,
                Description="Streamclip shared Whisper",
                VpcId=vpc_id,
            )
        except ClientError as exc:
            if exc.response.get("Error", {}).get("Code") != "InvalidGroup.Duplicate":
                raise
            groups = (
                client.describe_security_groups(
                    Filters=[
                        {"Name": "vpc-id", "Values": [vpc_id]},
                        {"Name": "group-name", "Values": [name]},
                    ]
                ).get("SecurityGroups")
                or []
            )
            if not groups:
                return ids, ""
            sg = groups[0]["GroupId"]
        else:
            sg = created["GroupId"]
    try:
        client.create_tags(Resources=[sg], Tags=[{"Key": "Name", "Value": name}])
    except ClientError:
        pass
    _open_asr_port_public(client, sg)
    return ids, sg


def _other_region_targets(settings: Settings) -> list[tuple[str, Any, list[str], str]]:
    """(region, client, subnets, security group) for every EU region except home."""
    home = _home_region(settings)
    targets: list[tuple[str, Any, list[str], str]] = []
    for region in ASR_EU_REGIONS:
        if region == home:
            continue
        try:
            client = _ec2(settings, region)
            subnets, sg = _public_network(client)
        except Exception as exc:  # noqa: BLE001 — one dry region must not skip the rest
            log.warning("asr_spot_region_skipped", region=region, error=str(exc)[:160])
            continue
        if not subnets or not sg:
            log.warning("asr_spot_region_skipped", region=region, error="no_default_vpc")
            continue
        targets.append((region, client, subnets, sg))
    return targets


def _tagged(client) -> list[dict[str, Any]]:
    described = client.describe_instances(
        Filters=[
            {"Name": "tag:Name", "Values": [ASR_NODE_NAME]},
            {"Name": "tag:Role", "Values": ["asr"]},
            {
                "Name": "instance-state-name",
                "Values": ["pending", "running", "stopping", "stopped", "shutting-down"],
            },
        ]
    )
    found: list[dict[str, Any]] = []
    for reservation in described.get("Reservations") or []:
        found.extend(reservation.get("Instances") or [])
    found.sort(key=lambda row: row.get("LaunchTime") or datetime.min.replace(tzinfo=UTC))
    return found


def _terminate_ids(instance_ids: list[str], by_id: dict[str, Any], fallback) -> None:
    """Stop or terminate may span regions. Group ids by the client that sees them."""
    groups: dict[int, tuple[Any, list[str]]] = {}
    for instance_id in instance_ids:
        if not instance_id:
            continue
        client = by_id.get(instance_id, fallback)
        key = id(client)
        if key not in groups:
            groups[key] = (client, [])
        groups[key][1].append(instance_id)
    for client, group in groups.values():
        _terminate(client, group)


def _terminate(client, instance_ids: list[str]) -> None:
    from botocore.exceptions import ClientError

    ids = [item for item in instance_ids if item]
    if not ids:
        return
    try:
        client.terminate_instances(InstanceIds=ids)
    except ClientError as exc:
        log.warning(
            "asr_spot_terminate_failed",
            error=str(exc.response.get("Error", {}).get("Code", ""))[:120],
        )
    log.info("asr_spot_terminated", instance_ids=ids)


def _instance_types(settings: Settings) -> list[str]:
    """Configured GPU first, then the smaller types, without duplicates."""
    primary = (settings.asr_instance_type or "g6f.large").strip() or "g6f.large"
    ordered = [primary, *ASR_FALLBACK_INSTANCE_TYPES]
    seen: set[str] = set()
    types: list[str] = []
    for name in ordered:
        if name and name not in seen:
            seen.add(name)
            types.append(name)
    return types


def _launch(client, settings: Settings) -> str | None:
    """Spot only. Home region first, then any other EU region that has a GPU."""
    global _LAST_LAUNCH_ERROR, _LAST_INSTANCE_TYPE, _LAST_REGION

    from app.services.ingest_launcher import AwsSpotLauncher

    _LAST_LAUNCH_ERROR = ""
    _LAST_INSTANCE_TYPE = ""
    _LAST_REGION = _home_region(settings)

    security_group_id = settings.ingest_ec2_security_group_id or ""
    _open_asr_port(client, security_group_id)
    ami = _ami_id(client)
    launcher = AwsSpotLauncher(settings)
    subnets = launcher._candidate_subnets(client, settings.ingest_ec2_subnet_id or "")
    user_data = user_data_gzip(settings)
    capacity = {
        "InsufficientInstanceCapacity",
        "InsufficientFreeAddressesInSubnet",
        "MaxSpotInstanceCountExceeded",
        "SpotMaxPriceTooLow",
        "Unsupported",
    }
    launched = _launch_types(
        client,
        subnets=subnets,
        ami=ami,
        user_data=user_data,
        security_group_id=security_group_id,
        settings=settings,
        capacity=capacity,
    )
    if launched == "fatal":
        return None
    if isinstance(launched, str) and launched:
        return launched
    for region, foreign, foreign_subnets, foreign_sg in _other_region_targets(settings):
        log.warning("asr_spot_region_fallback", region=region, error=_LAST_LAUNCH_ERROR)
        try:
            foreign_ami = _ami_id(foreign)
        except Exception as exc:  # noqa: BLE001
            log.warning("asr_spot_region_skipped", region=region, error=str(exc)[:160])
            continue
        launched = _launch_types(
            foreign,
            subnets=foreign_subnets,
            ami=foreign_ami,
            user_data=user_data,
            security_group_id=foreign_sg,
            settings=settings,
            capacity=capacity,
        )
        if launched == "fatal":
            return None
        if isinstance(launched, str) and launched:
            _LAST_REGION = region
            return launched
    log.error("asr_spot_launch_failed", code=_LAST_LAUNCH_ERROR or "no_subnet")
    return None


def _launch_types(
    client,
    *,
    subnets: list[str],
    ami: str,
    user_data: bytes,
    security_group_id: str,
    settings: Settings,
    capacity: set[str],
) -> str | None:
    """One region's GPU types. 'fatal' stops the search. None means try the next region."""
    global _LAST_LAUNCH_ERROR

    types = _instance_types(settings)
    last_error = ""
    for instance_type in types:
        launched = _launch_type(
            client,
            instance_type=instance_type,
            subnets=subnets,
            ami=ami,
            user_data=user_data,
            security_group_id=security_group_id,
            settings=settings,
            capacity=capacity,
        )
        if launched == "fatal":
            return "fatal"
        if isinstance(launched, str) and launched:
            return launched
        last_error = _LAST_LAUNCH_ERROR or last_error
        if instance_type != types[-1]:
            log.warning(
                "asr_spot_fallback",
                instance_type=instance_type,
                region=_client_region(client),
                error=last_error,
            )
    _LAST_LAUNCH_ERROR = last_error or "no_subnet"
    return None


def _launch_type(
    client,
    *,
    instance_type: str,
    subnets: list[str],
    ami: str,
    user_data: bytes,
    security_group_id: str,
    settings: Settings,
    capacity: set[str],
) -> str | None:
    """Try one GPU type in every subnet. 'fatal' stops the whole launch."""
    global _LAST_LAUNCH_ERROR, _LAST_INSTANCE_TYPE
    from botocore.exceptions import ClientError

    last_error = ""
    for subnet_id in subnets:
        params: dict[str, Any] = {
            "ImageId": ami,
            "InstanceType": instance_type,
            "MinCount": 1,
            "MaxCount": 1,
            "UserData": user_data,
            "MetadataOptions": {
                "HttpTokens": "required",
                "HttpEndpoint": "enabled",
                "HttpPutResponseHopLimit": 1,
            },
            "InstanceMarketOptions": {
                "MarketType": "spot",
                "SpotOptions": {
                    "SpotInstanceType": "persistent",
                    "InstanceInterruptionBehavior": "stop",
                },
            },
            # A failed model load runs `shutdown -h`. Stop, so the weight disk stays.
            "InstanceInitiatedShutdownBehavior": "stop",
            "NetworkInterfaces": [
                {
                    "DeviceIndex": 0,
                    "SubnetId": subnet_id,
                    "Groups": [security_group_id],
                    "AssociatePublicIpAddress": True,
                }
            ],
            "TagSpecifications": [
                {
                    "ResourceType": "instance",
                    "Tags": [
                        {"Key": "Name", "Value": ASR_NODE_NAME},
                        {"Key": "Role", "Value": "asr"},
                    ],
                }
            ],
        }
        if settings.ingest_ec2_instance_profile:
            params["IamInstanceProfile"] = {"Name": settings.ingest_ec2_instance_profile}
        try:
            response = client.run_instances(**params)
        except ClientError as exc:
            code = exc.response.get("Error", {}).get("Code", "") or "launch_failed"
            last_error = code
            _LAST_LAUNCH_ERROR = code
            if code not in capacity:
                log.error("asr_spot_launch_failed", code=code, subnet_id=subnet_id)
                return "fatal"
            log.warning(
                "asr_spot_capacity",
                code=code,
                subnet_id=subnet_id,
                instance_type=instance_type,
            )
            continue
        instance_id = response["Instances"][0]["InstanceId"]
        _LAST_LAUNCH_ERROR = ""
        _LAST_INSTANCE_TYPE = instance_type
        log.info(
            "asr_spot_launched",
            instance_id=instance_id,
            subnet_id=subnet_id,
            instance_type=instance_type,
        )
        return instance_id
    _LAST_LAUNCH_ERROR = last_error or "no_subnet"
    return None


def _by_id(client, instance_id: str) -> dict[str, Any] | None:
    """The instance we already launched, even before its Name tag is visible."""
    from botocore.exceptions import ClientError

    try:
        described = client.describe_instances(InstanceIds=[instance_id])
    except ClientError as exc:
        code = exc.response.get("Error", {}).get("Code", "")
        if code in {"InvalidInstanceID.NotFound", "InvalidInstanceID.Malformed"}:
            return None
        raise
    reservations = described.get("Reservations") or []
    if not reservations or not reservations[0].get("Instances"):
        return None
    instance = reservations[0]["Instances"][0]
    if _state(instance) in {"pending", "running", "stopping", "stopped"}:
        return instance
    return None


def _stop(client, instance_ids: list[str]) -> str:
    """Stop a persistent spot so the model volume survives. Returns the outcome."""
    from botocore.exceptions import ClientError

    ids = [item for item in instance_ids if item]
    if not ids:
        return "failed"
    try:
        client.stop_instances(InstanceIds=ids)
    except ClientError as exc:
        code = exc.response.get("Error", {}).get("Code", "")
        # A one-time spot cannot be stopped. Terminate it so the next launch
        # is a persistent request that can be stopped and started again.
        if code in {"UnsupportedOperation", "IncorrectSpotRequestState"}:
            log.warning("asr_spot_stop_unsupported", code=code, instance_ids=ids)
            _terminate(client, ids)
            return "terminated"
        if code == "IncorrectInstanceState":
            return "stopped"
        log.warning("asr_spot_stop_failed", code=code, instance_ids=ids)
        return "failed"
    log.info("asr_spot_stopped", instance_ids=ids)
    return "stopped"


def _start(client, instance_id: str) -> bool:
    """Start a stopped spot. IncorrectInstanceState means it is already moving."""
    from botocore.exceptions import ClientError

    if not instance_id:
        return False
    try:
        client.start_instances(InstanceIds=[instance_id])
    except ClientError as exc:
        code = exc.response.get("Error", {}).get("Code", "")
        if code == "IncorrectInstanceState":
            return True
        log.warning("asr_spot_start_failed", code=code, instance_id=instance_id)
        return False
    log.info("asr_spot_started", instance_id=instance_id)
    return True


def _private_ip(instance: dict[str, Any]) -> str:
    return (instance.get("PrivateIpAddress") or "").strip()


def _reach_host(instance: dict[str, Any] | None) -> str:
    """Private IP on the ingest VPC. Public IP when the GPU is in another EU region."""
    if not instance:
        return ""
    if str(instance.get("_asr_region") or "").strip():
        return (instance.get("PublicIpAddress") or "").strip()
    return _private_ip(instance)


def _state(instance: dict[str, Any]) -> str:
    return ((instance.get("State") or {}).get("Name") or "").strip()


def _parse_time(raw: Any) -> datetime | None:
    if not raw:
        return None
    try:
        when = datetime.fromisoformat(str(raw))
    except ValueError:
        return None
    if when.tzinfo is None:
        when = when.replace(tzinfo=UTC)
    return when


def _idle_due(since: datetime | None, now: datetime) -> bool:
    """True once the platform has had no live for the idle window."""
    if since is None:
        return False
    return now - since >= timedelta(seconds=ASR_IDLE_SECONDS)


def _as_utc(value: datetime | None) -> datetime | None:
    if value is None:
        return None
    if value.tzinfo is None:
        return value.replace(tzinfo=UTC)
    return value


async def _open_session_anchor(session: AsyncSession) -> datetime | None:
    """Newest media or start time on an open session. None when none are open."""
    from app.models.enums import StreamSessionStatus
    from app.models.media import StreamSession

    rows = (
        await session.scalars(
            select(StreamSession).where(
                StreamSession.status.in_(
                    (
                        StreamSessionStatus.PENDING,
                        StreamSessionStatus.LIVE,
                        StreamSessionStatus.INTERRUPTED,
                        StreamSessionStatus.FINALIZING,
                    )
                )
            )
        )
    ).all()
    latest: datetime | None = None
    for row in rows:
        anchor = _as_utc(row.last_media_at or row.started_at or row.created_at)
        if anchor is not None and (latest is None or anchor > latest):
            latest = anchor
    return latest if rows else None


async def _asr_needed(session: AsyncSession) -> bool:
    """True only while an open session has had media or just started.

    A session left in ``live`` with no recent bytes does not count. The idle
    window is this same 15 minutes, so the spot stops then, not half an hour
    after we notice.
    """
    anchor = await _open_session_anchor(session)
    if anchor is None:
        return False
    return datetime.now(UTC) - anchor < timedelta(seconds=ASR_IDLE_SECONDS)


def _ensure_node(session: AsyncSession, settings: Settings, node: IngestNode | None) -> IngestNode:
    if node is not None:
        return node
    node = IngestNode(
        id=uuid7(),
        name=ASR_NODE_NAME,
        kind=IngestNodeKind.DEDICATED,
        status=IngestNodeStatus.STARTING,
        region=settings.ingest_ec2_region or settings.s3_region or "eu-north-1",
        instance_type=(settings.asr_instance_type or "g6f.large").strip(),
        capacity_streams=0,
        active_streams=0,
        details={"spot": True, "asr_port": ASR_PORT},
    )
    session.add(node)
    return node


def _attempts(details: dict[str, Any]) -> int:
    try:
        return int(details.get("start_attempts") or 0)
    except (TypeError, ValueError):
        return 0


def _load_failures(details: dict[str, Any]) -> int:
    try:
        return int(details.get("load_failures") or 0)
    except (TypeError, ValueError):
        return 0


def _count_load_failure(details: dict[str, Any]) -> int:
    """Count a crashed boot once, until the next start is issued."""
    if details.get("failure_counted"):
        return _load_failures(details)
    count = _load_failures(details) + 1
    details["load_failures"] = count
    details["failure_counted"] = True
    return count


def _reset_load_budget(details: dict[str, Any]) -> None:
    details["load_failures"] = 0
    details.pop("failure_counted", None)
    details.pop("fatal", None)


def _retry_blocked(details: dict[str, Any], now: datetime) -> bool:
    """Hold a failed burst for 90s, then clear the counter so the live can retry.

    Three failures must not silence transcription for the rest of the live.
    """
    if _attempts(details) < ASR_START_ATTEMPTS:
        details.pop("retry_after", None)
        return False
    until = _parse_time(details.get("retry_after"))
    if until is None:
        details["retry_after"] = (now + timedelta(seconds=ASR_RETRY_COOLDOWN_SECONDS)).isoformat()
        return True
    if now < until:
        return True
    details["start_attempts"] = 0
    details.pop("retry_after", None)
    return False


async def _node(session: AsyncSession) -> IngestNode | None:
    return await session.scalar(
        select(IngestNode).where(IngestNode.name == ASR_NODE_NAME).with_for_update()
    )


def _remember(node: IngestNode, instance: dict[str, Any] | None, instance_id: str) -> None:
    now = datetime.now(UTC)
    host = _reach_host(instance)
    state = _state(instance) if instance else "pending"
    if node.instance_id != instance_id or node.launched_at is None:
        node.launched_at = now
    node.instance_id = instance_id
    node.instance_type = (instance or {}).get("InstanceType") or node.instance_type
    node.public_hostname = host or None
    node.terminated_at = None
    node.last_heartbeat_at = now
    details = dict(node.details) if isinstance(node.details, dict) else {}
    details["spot"] = True
    details["asr_port"] = ASR_PORT
    foreign = str((instance or {}).get("_asr_region") or "").strip()
    if foreign:
        node.region = foreign
        details["region"] = foreign
    if state:
        details["power"] = state
    details.pop("terminate_after", None)
    node.details = details
    phase = str(details.get("load_phase") or "")
    # No report yet: a running box is ready, same as before the loader started posting.
    # A reported download or error stays "starting" until the model is actually up.
    if details.get("fatal"):
        node.status = IngestNodeStatus.STARTING
    elif state == "running" and host and phase in ("", "ready"):
        node.status = IngestNodeStatus.READY
    else:
        node.status = IngestNodeStatus.STARTING


async def current_url(session: AsyncSession) -> str:
    """Private URL of the shared spot, or empty while it is still booting."""
    node = await session.scalar(select(IngestNode).where(IngestNode.name == ASR_NODE_NAME))
    if node is None or node.status not in (IngestNodeStatus.READY, IngestNodeStatus.STARTING):
        return ""
    if _details_of(node).get("fatal"):
        return ""
    host = (node.public_hostname or "").strip()
    if not host:
        return ""
    return f"http://{host}:{ASR_PORT}"


def apply_report(node: IngestNode, payload: dict[str, Any]) -> None:
    """Store the speech box log, download progress, and a fatal load error."""
    details = _details_of(node)
    phase = str(payload.get("phase") or "").strip()[:32]
    try:
        progress: int | None = max(0, min(100, int(payload.get("progress"))))
    except (TypeError, ValueError):
        progress = None
    detail = str(payload.get("detail") or "").replace("\n", " ").strip()[:200]
    lines: list[str] = []
    raw_lines = payload.get("lines")
    if isinstance(raw_lines, list):
        for line in raw_lines[-60:]:
            text = str(line).replace("\n", " ").strip()[:240]
            if text:
                lines.append(text)
    details["load_phase"] = phase or None
    details["load_progress"] = progress
    details["load_detail"] = detail or None
    details["log"] = lines
    fatal = bool(payload.get("fatal")) or phase == "error"
    if fatal:
        details["fatal"] = True
        details["error"] = detail or "model_load_failed"
        details["power"] = "stopping"
        node.status = IngestNodeStatus.STARTING
    elif phase == "ready":
        _reset_load_budget(details)
        details.pop("error", None)
        details["power"] = "running"
        if (node.public_hostname or "").strip():
            node.status = IngestNodeStatus.READY
    elif phase in {"booting", "downloading", "loading"}:
        node.status = IngestNodeStatus.STARTING
    node.details = details
    node.last_heartbeat_at = datetime.now(UTC)


async def current_error(session: AsyncSession) -> str:
    """Why the URL is empty. The ingest box copies this into the analysis log."""
    node = await session.scalar(select(IngestNode).where(IngestNode.name == ASR_NODE_NAME))
    if node is None:
        return "no_node"
    details = _details_of(node)
    err = str(details.get("error") or "").strip()
    power = str(details.get("power") or "").strip()
    if _attempts(details) >= ASR_START_ATTEMPTS and details.get("retry_after"):
        return f"retry_wait:{err or power or 'launch_failed'}"[:160]
    return (err or power or "starting")[:160]


async def reconcile(session: AsyncSession, settings: Settings) -> None:
    """Start the shared spot while a live exists. Stop it when none do.

    Failures are logged. A transcription miss must not stop the drain cron.
    """
    if settings.environment == "test" or not settings.ingest_launcher_configured:
        return
    if not _hook(settings):
        log.warning("asr_spot_skipped", reason="no_hook")
        return
    try:
        await _reconcile(session, settings)
    except Exception as exc:
        log.error("asr_spot_reconcile_failed", error=str(exc)[:300])


def _details_of(node: IngestNode | None) -> dict[str, Any]:
    if node is None or not isinstance(node.details, dict):
        return {}
    return dict(node.details)


async def _park(
    session: AsyncSession,
    settings: Settings,
    client: Any,
    by_id: dict[str, Any],
    node: IngestNode | None,
    running: list[dict[str, Any]],
    stopped: list[dict[str, Any]],
    now: datetime,
) -> None:
    """Leave the warm spot running through the idle window, then stop it."""
    import asyncio

    if node is None and not running and not stopped:
        return
    node = _ensure_node(session, settings, node)
    keeper = (running or stopped or [None])[-1]
    keeper_id = (keeper or {}).get("InstanceId") or node.instance_id or ""
    extras = [
        row.get("InstanceId") or ""
        for row in running + stopped
        if (row.get("InstanceId") or "") not in {"", keeper_id}
    ]
    if extras:
        await asyncio.to_thread(_terminate_ids, extras, by_id, client)
    details = _details_of(node)
    if not running:
        details["power"] = "stopped"
        details["start_attempts"] = 0
        details.pop("idle_since", None)
        details.pop("retry_after", None)
        _reset_load_budget(details)
        node.details = details
        node.instance_id = keeper_id or None
        node.public_hostname = None
        node.status = IngestNodeStatus.TERMINATED
        node.terminated_at = node.terminated_at or now
        await session.flush()
        return
    since = _parse_time(details.get("idle_since"))
    if since is None:
        # A session that has already been quiet for the whole window stops now.
        # A live that just ended starts the 15-minute clock from this moment.
        anchor = await _open_session_anchor(session)
        since = anchor if anchor is not None and _idle_due(anchor, now) else now
        details["idle_since"] = since.isoformat()
        details["start_attempts"] = 0
        details.pop("retry_after", None)
        _reset_load_budget(details)
        details["power"] = "running"
        node.details = details
        _remember(node, running[-1], keeper_id)
        if not _idle_due(since, now):
            log.info("asr_spot_idle_started", idle_seconds=ASR_IDLE_SECONDS)
            await session.flush()
            return
        await session.flush()
    if not _idle_due(since, now):
        return
    outcome = await asyncio.to_thread(_stop, by_id.get(keeper_id, client), [keeper_id])
    if outcome == "failed":
        return
    details.pop("idle_since", None)
    details["start_attempts"] = 0
    details["power"] = outcome
    node.details = details
    node.instance_id = None if outcome == "terminated" else keeper_id or None
    node.public_hostname = None
    node.status = IngestNodeStatus.TERMINATED
    node.terminated_at = now
    await session.flush()
    log.info("asr_spot_idle_stopped", outcome=outcome, instance_id=node.instance_id)


async def _reconcile(session: AsyncSession, settings: Settings) -> None:
    import asyncio

    needed = await _asr_needed(session)
    node = await _node(session)
    client = _client(settings)
    instances = await asyncio.to_thread(_tagged, client)
    by_id: dict[str, Any] = {
        row.get("InstanceId") or "": client for row in instances if row.get("InstanceId")
    }
    stored = _stored_region(node, settings)
    if stored != _home_region(settings):
        foreign = _ec2(settings, stored)
        extra = await asyncio.to_thread(_tagged, foreign)
        for row in extra:
            row["_asr_region"] = stored
            instance_id = row.get("InstanceId") or ""
            if instance_id and instance_id not in by_id:
                instances.append(row)
                by_id[instance_id] = foreign
        if node is not None and node.instance_id and node.instance_id not in by_id:
            known = await asyncio.to_thread(_by_id, foreign, node.instance_id)
            if known is not None:
                known["_asr_region"] = stored
                instances.append(known)
                by_id[node.instance_id] = foreign
    if node is not None and node.instance_id and node.instance_id not in by_id:
        known = await asyncio.to_thread(_by_id, client, node.instance_id)
        if known is not None and all(
            row.get("InstanceId") != known.get("InstanceId") for row in instances
        ):
            instances.append(known)
            by_id[node.instance_id] = client
    now = datetime.now(UTC)
    running = [row for row in instances if _state(row) in {"pending", "running", "stopping"}]
    stopped = [row for row in instances if _state(row) == "stopped"]
    if not needed:
        await _park(session, settings, client, by_id, node, running, stopped, now)
        return

    details = _details_of(node)
    if details.get("idle_since"):
        # A live ended and another one has opened. Fresh budget of three boots.
        _reset_load_budget(details)
    details.pop("idle_since", None)
    booting = any(_state(row) in {"pending", "stopping"} for row in running)
    if details.get("fatal") and not any(_state(row) == "running" for row in running):
        node = _ensure_node(session, settings, node)
        if booting:
            node.details = details
            await session.flush()
            return
        count = _count_load_failure(details)
        # The boot that just died is one failure. Three further starts are allowed.
        if count > ASR_START_ATTEMPTS:
            details["power"] = "stopped"
            node.details = details
            keeper = (stopped or running or [None])[-1]
            node.instance_id = (keeper or {}).get("InstanceId") or node.instance_id
            node.public_hostname = None
            node.status = IngestNodeStatus.TERMINATED
            await session.flush()
            log.warning(
                "asr_spot_held_after_error",
                attempts=count,
                error=str(details.get("error") or "")[:160],
            )
            return
        details.pop("fatal", None)
        log.info("asr_spot_load_retry", attempt=count, limit=ASR_START_ATTEMPTS)
    if running:
        keep = running[-1]
        extras = [row.get("InstanceId") or "" for row in running[:-1]]
        extras += [row.get("InstanceId") or "" for row in stopped]
        if extras:
            await asyncio.to_thread(_terminate_ids, list(dict.fromkeys(extras)), by_id, client)
        node = _ensure_node(session, settings, node)
        details["start_attempts"] = 0
        details.pop("retry_after", None)
        if not details.get("fatal"):
            details.pop("error", None)
        details["power"] = "stopping" if details.get("fatal") else "running"
        node.details = details
        _remember(node, keep, keep.get("InstanceId") or "")
        await session.flush()
        return

    attempts = _attempts(details)
    if node is not None and node.instance_id and not running and not stopped:
        # RunInstances succeeded but Describe has not caught up, or the spot
        # is still moving. A second launch here would start a duplicate.
        age = now - (node.launched_at or now)
        if age < timedelta(minutes=3):
            node.details = details
            await session.flush()
            return
        details["start_attempts"] = attempts + 1
        attempts = _attempts(details)
        node.instance_id = None
    if stopped:
        keep = stopped[-1]
        extras = [row.get("InstanceId") or "" for row in stopped[:-1]]
        if extras:
            await asyncio.to_thread(_terminate_ids, extras, by_id, client)
        node = _ensure_node(session, settings, node)
        keeper_id = keep.get("InstanceId") or ""
        if _retry_blocked(details, now):
            details["power"] = "retry_wait"
            node.details = details
            node.instance_id = keeper_id or node.instance_id
            log.warning(
                "asr_spot_start_gave_up",
                attempts=ASR_START_ATTEMPTS,
                error=str(details.get("error") or "")[:120],
            )
            await session.flush()
            return
        attempts = _attempts(details)
        started = await asyncio.to_thread(_start, by_id.get(keeper_id, client), keeper_id)
        if not started:
            details["start_attempts"] = attempts + 1
            details["error"] = "start_failed"
        else:
            details.pop("error", None)
            details.pop("failure_counted", None)
        details["power"] = "starting"
        node.details = details
        _remember(node, None, keeper_id)
        await session.flush()
        return

    if _retry_blocked(details, now):
        details["power"] = "retry_wait"
        log.warning(
            "asr_spot_launch_gave_up",
            attempts=ASR_START_ATTEMPTS,
            error=str(details.get("error") or "")[:120],
        )
        if node is not None:
            node.details = details
            await session.flush()
        return
    attempts = _attempts(details)
    instance_id = await asyncio.to_thread(_launch, client, settings)
    node = _ensure_node(session, settings, node)
    details["start_attempts"] = attempts + (0 if instance_id else 1)
    details["power"] = "starting"
    if instance_id:
        details.pop("error", None)
        details.pop("retry_after", None)
        details.pop("failure_counted", None)
    elif _LAST_LAUNCH_ERROR:
        details["error"] = _LAST_LAUNCH_ERROR[:120]
    node.details = details
    if instance_id:
        if _LAST_INSTANCE_TYPE:
            node.instance_type = _LAST_INSTANCE_TYPE
        if _LAST_REGION and _LAST_REGION != _home_region(settings):
            node.region = _LAST_REGION
            details["region"] = _LAST_REGION
            node.details = details
        _remember(node, None, instance_id)
    await session.flush()
