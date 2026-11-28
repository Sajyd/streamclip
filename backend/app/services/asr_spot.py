"""One shared g6f.large Whisper spot for every live.

It starts while any ingest spot is up and is terminated once the last live
has finished its idle margin. Spot only: no on-demand fallback. The box is
not left running between streams.

Audio is posted from the ingest spots to the private IP. A public IP exists
only so the box can download the model (the subnets have no NAT). Port 8081
accepts traffic from the ingest security group, not from the internet.
"""

from __future__ import annotations

import gzip
import shlex
from datetime import UTC, datetime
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
_ACTIVE = (
    IngestNodeStatus.STARTING,
    IngestNodeStatus.READY,
    IngestNodeStatus.DRAINING,
)
_AMI_CACHE: str | None = None


def _hook(settings: Settings) -> str:
    secret = settings.ingest_hook_secret
    return secret.get_secret_value() if secret is not None else ""


def _asr_server_source() -> str:
    return '''import hmac
import json
import os
import tempfile
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

from faster_whisper import WhisperModel

HOOK = os.environ.get("HOOK") or ""
MODEL = os.environ.get("ASR_MODEL") or "Systran/faster-whisper-large-v3-turbo"
_lock = threading.Lock()
_model = WhisperModel(
    MODEL, device="cuda", compute_type="int8", cpu_threads=2, num_workers=1
)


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
        self._send(200, {"ok": True})

    def do_POST(self):
        if self.path.split("?", 1)[0] != "/transcribe":
            self._send(404, {})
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
                segments, _info = _model.transcribe(
                    path,
                    word_timestamps=True,
                    vad_filter=True,
                    beam_size=1,
                    condition_on_previous_text=False,
                )
                text, words = _words(segments)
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
    if "\n" in hook or "\n" in model:
        raise RuntimeError("ASR boot env contains a newline")
    env = f"HOOK={shlex.quote(hook)}\nASR_MODEL={shlex.quote(model)}\n"
    server = _asr_server_source()
    if "\nSTREAMCLIP_ASR_PY\n" in f"\n{server}\n":
        raise RuntimeError("ASR server contains the user-data end marker")
    return (
        "#!/bin/bash\n"
        "set -eo pipefail\n"
        "umask 077\n"
        "mkdir -p /var/lib/streamclip /usr/local/bin /etc/streamclip\n"
        "cat > /etc/streamclip/asr.env <<'STREAMCLIP_ASR_ENV'\n"
        + env
        + "STREAMCLIP_ASR_ENV\n"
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
        "  exit 1\n"
        "fi\n"
        "python3 -c 'import faster_whisper' >/dev/null 2>&1"
        " || python3 -m pip install -q 'faster-whisper>=1.1.1'\n"
        "exec python3 /usr/local/bin/streamclip-asr.py\n"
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
        "Restart=always\n"
        "RestartSec=5\n"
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


def _client(settings: Settings):
    from app.aws.session import boto3_session

    return boto3_session(settings).client(
        "ec2",
        region_name=settings.ingest_ec2_region or settings.s3_region or "eu-north-1",
    )


def _ami_id(client) -> str:
    """NVIDIA driver AMI when the region has one, otherwise plain Amazon Linux."""
    global _AMI_CACHE
    if _AMI_CACHE:
        return _AMI_CACHE
    filters = [
        (
            "Deep Learning Base OSS Nvidia Driver GPU AMI (Amazon Linux 2023)*",
            ["amazon"],
        ),
        ("al2023-ami-2023*-kernel-*-x86_64", ["amazon"]),
    ]
    for name, owners in filters:
        images = client.describe_images(
            Owners=owners,
            Filters=[
                {"Name": "name", "Values": [name]},
                {"Name": "state", "Values": ["available"]},
                {"Name": "architecture", "Values": ["x86_64"]},
            ],
        ).get("Images") or []
        if images:
            images.sort(key=lambda row: row.get("CreationDate") or "", reverse=True)
            _AMI_CACHE = images[0]["ImageId"]
            return _AMI_CACHE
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


def _tagged(client) -> list[dict[str, Any]]:
    described = client.describe_instances(
        Filters=[
            {"Name": "tag:Name", "Values": [ASR_NODE_NAME]},
            {"Name": "tag:Role", "Values": ["asr"]},
            {
                "Name": "instance-state-name",
                "Values": ["pending", "running", "stopping", "shutting-down"],
            },
        ]
    )
    found: list[dict[str, Any]] = []
    for reservation in described.get("Reservations") or []:
        found.extend(reservation.get("Instances") or [])
    found.sort(key=lambda row: row.get("LaunchTime") or datetime.min.replace(tzinfo=UTC))
    return found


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


def _launch(client, settings: Settings) -> str | None:
    """Spot only, across the public subnets. Returns the new instance id."""
    from botocore.exceptions import ClientError

    from app.services.ingest_launcher import AwsSpotLauncher

    security_group_id = settings.ingest_ec2_security_group_id or ""
    _open_asr_port(client, security_group_id)
    ami = _ami_id(client)
    launcher = AwsSpotLauncher(settings)
    subnets = launcher._candidate_subnets(client, settings.ingest_ec2_subnet_id or "")
    user_data = user_data_gzip(settings)
    instance_type = (settings.asr_instance_type or "g6f.large").strip()
    capacity = {
        "InsufficientInstanceCapacity",
        "InsufficientFreeAddressesInSubnet",
        "MaxSpotInstanceCountExceeded",
        "SpotMaxPriceTooLow",
        "Unsupported",
    }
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
                "SpotOptions": {"InstanceInterruptionBehavior": "terminate"},
            },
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
            code = exc.response.get("Error", {}).get("Code", "")
            last_error = code
            if code not in capacity:
                log.error("asr_spot_launch_failed", code=code, subnet_id=subnet_id)
                return None
            log.warning("asr_spot_capacity", code=code, subnet_id=subnet_id)
            continue
        instance_id = response["Instances"][0]["InstanceId"]
        log.info(
            "asr_spot_launched",
            instance_id=instance_id,
            subnet_id=subnet_id,
            instance_type=instance_type,
        )
        return instance_id
    log.error("asr_spot_launch_failed", code=last_error or "no_subnet")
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
    if _state(instance) in {"pending", "running"}:
        return instance
    return None


def _private_ip(instance: dict[str, Any]) -> str:
    return (instance.get("PrivateIpAddress") or "").strip()


def _state(instance: dict[str, Any]) -> str:
    return ((instance.get("State") or {}).get("Name") or "").strip()


def _grace_open(node: IngestNode, now: datetime) -> bool:
    """A draining ingest spot still needs Whisper until its idle margin elapses."""
    if node.status is not IngestNodeStatus.DRAINING:
        return True
    details = node.details if isinstance(node.details, dict) else {}
    raw = details.get("terminate_after")
    if not raw:
        return True
    try:
        when = datetime.fromisoformat(str(raw))
    except ValueError:
        return True
    if when.tzinfo is None:
        when = when.replace(tzinfo=UTC)
    return when > now


async def _asr_needed(session: AsyncSession) -> bool:
    """True while an ingest spot is up, or still inside its idle margin."""
    rows = (
        await session.scalars(
            select(IngestNode).where(
                IngestNode.name.startswith("dedicated-"),
                IngestNode.kind == IngestNodeKind.DEDICATED,
                IngestNode.status.in_(_ACTIVE),
            )
        )
    ).all()
    now = datetime.now(UTC)
    return any(_grace_open(node, now) for node in rows)


async def _node(session: AsyncSession) -> IngestNode | None:
    return await session.scalar(
        select(IngestNode).where(IngestNode.name == ASR_NODE_NAME).with_for_update()
    )


def _remember(node: IngestNode, instance: dict[str, Any] | None, instance_id: str) -> None:
    now = datetime.now(UTC)
    host = _private_ip(instance) if instance else ""
    state = _state(instance) if instance else "pending"
    node.instance_id = instance_id
    node.instance_type = (instance or {}).get("InstanceType") or node.instance_type
    node.public_hostname = host or None
    node.status = (
        IngestNodeStatus.READY if state == "running" and host else IngestNodeStatus.STARTING
    )
    node.terminated_at = None
    node.launched_at = node.launched_at or now
    node.last_heartbeat_at = now
    details = dict(node.details) if isinstance(node.details, dict) else {}
    details["spot"] = True
    details["asr_port"] = ASR_PORT
    details.pop("terminate_after", None)
    node.details = details


async def current_url(session: AsyncSession) -> str:
    """Private URL of the shared spot, or empty while it is still booting."""
    node = await session.scalar(select(IngestNode).where(IngestNode.name == ASR_NODE_NAME))
    if node is None or node.status not in (IngestNodeStatus.READY, IngestNodeStatus.STARTING):
        return ""
    host = (node.public_hostname or "").strip()
    if not host:
        return ""
    return f"http://{host}:{ASR_PORT}"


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
    except Exception as exc:  # noqa: BLE001
        log.error("asr_spot_reconcile_failed", error=str(exc)[:300])


async def _reconcile(session: AsyncSession, settings: Settings) -> None:
    import asyncio

    needed = await _asr_needed(session)
    node = await _node(session)
    client = _client(settings)
    instances = await asyncio.to_thread(_tagged, client)
    running = [row for row in instances if _state(row) in {"pending", "running"}]
    if node is not None and node.instance_id and node.status in _ACTIVE:
        known = await asyncio.to_thread(_by_id, client, node.instance_id)
        if known is not None and all(
            row.get("InstanceId") != known.get("InstanceId") for row in running
        ):
            running.append(known)
    if not needed:
        ids = [row.get("InstanceId") or "" for row in instances]
        if node is not None and node.instance_id:
            ids.append(node.instance_id)
        if ids:
            await asyncio.to_thread(_terminate, client, list(dict.fromkeys(ids)))
        if node is not None and node.status is not IngestNodeStatus.TERMINATED:
            node.status = IngestNodeStatus.TERMINATED
            node.terminated_at = datetime.now(UTC)
            node.public_hostname = None
            node.instance_id = None
            await session.flush()
        return
    if not running:
        instance_id = await asyncio.to_thread(_launch, client, settings)
        if not instance_id:
            return
        if node is None:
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
        _remember(node, None, instance_id)
        await session.flush()
        return
    keep = running[-1]
    extras = [row.get("InstanceId") or "" for row in running[:-1]]
    if extras:
        await asyncio.to_thread(_terminate, client, extras)
    if node is None:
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
    _remember(node, keep, keep.get("InstanceId") or "")
    await session.flush()
