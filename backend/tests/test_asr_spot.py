"""The shared Whisper spot is spot-only and stays inside the user-data cap."""

from __future__ import annotations

import base64
import gzip
import uuid
from datetime import UTC, datetime, timedelta

import pytest
from botocore.exceptions import ClientError
from botocore.handlers import base64_encode_user_data
from sqlalchemy import select

from app.models.enums import IngestNodeStatus, IngestProtocol, StreamSessionStatus
from app.models.media import IngestNode, StreamSession
from app.services import asr_spot
from tests.helpers import register


class _Secret:
    def get_secret_value(self) -> str:
        return "hook-" + "a" * 40


class _Settings:
    ingest_hook_secret = _Secret()
    asr_model = "Systran/faster-whisper-large-v3-turbo"
    asr_instance_type = "g6f.large"
    ingest_ec2_security_group_id = "sg-ingest"
    ingest_ec2_subnet_id = "subnet-a"
    ingest_ec2_instance_profile = "streamclip-production-ingest-profile"
    ingest_ec2_region = "eu-north-1"
    s3_region = "eu-north-1"


class _Client:
    def __init__(self) -> None:
        self.calls: list[dict] = []
        self._subnet = 0

    def describe_images(self, **_kwargs):
        return {
            "Images": [
                {
                    "ImageId": "ami-asr",
                    "CreationDate": "2026-11-01T00:00:00.000Z",
                    "RootDeviceName": "/dev/xvda",
                }
            ]
        }

    def describe_subnets(self, **kwargs):
        if kwargs.get("SubnetIds"):
            return {"Subnets": [{"SubnetId": "subnet-a", "VpcId": "vpc-1"}]}
        return {
            "Subnets": [
                {"SubnetId": "subnet-a", "AvailabilityZone": "eu-north-1a"},
                {"SubnetId": "subnet-b", "AvailabilityZone": "eu-north-1b"},
            ]
        }

    def authorize_security_group_ingress(self, **_kwargs):
        return {}

    def run_instances(self, **kwargs):
        self._subnet += 1
        if self._subnet == 1:
            raise ClientError(
                {"Error": {"Code": "InsufficientInstanceCapacity", "Message": "full"}},
                "RunInstances",
            )
        self.calls.append(kwargs)
        return {"Instances": [{"InstanceId": "i-asr"}]}


def test_asr_user_data_stays_under_the_ec2_cap() -> None:
    asr_spot._AMI_CACHE = None
    blob = asr_spot.user_data_gzip(_Settings())
    script = gzip.decompress(blob).decode()
    params = {"UserData": blob}
    base64_encode_user_data(params)
    encoded = params["UserData"].encode("ascii")

    assert len(blob) <= 16384
    assert len(encoded) <= 25600
    assert base64.b64decode(encoded) == blob
    assert "faster-whisper" in script
    assert "threading.Event" in script
    assert "s3 cp" not in script
    assert "s3 sync" in script
    assert "shutdown -h now" in script
    assert "os._exit(0)" in script
    assert "HF_HUB_OFFLINE" in script
    assert ".ready" in script
    assert "HOOK=" in script
    server = asr_spot._asr_server_source()
    compile(server, "streamclip-asr.py", "exec")


def test_a_g4dn_setting_is_ignored() -> None:
    settings = _Settings()
    settings.asr_instance_type = "g4dn.xlarge"
    assert asr_spot._instance_types(settings) == ["g6f.large", "g6f.xlarge"]
    settings.asr_instance_type = "g5.xlarge"
    assert "g5.xlarge" not in asr_spot._instance_types(settings)
    settings.asr_instance_type = "g6.xlarge"
    assert asr_spot._instance_types(settings) == ["g6f.large", "g6f.xlarge"]


def test_launch_is_a_g6f_spot_and_does_not_fall_back_to_on_demand() -> None:
    asr_spot._AMI_CACHE = None
    client = _Client()
    instance_id = asr_spot._launch(client, _Settings())

    assert instance_id == "i-asr"
    assert len(client.calls) == 1
    params = client.calls[0]
    assert params["InstanceType"] == "g6f.large"
    spot = params["InstanceMarketOptions"]["SpotOptions"]
    assert params["InstanceMarketOptions"]["MarketType"] == "spot"
    assert spot["SpotInstanceType"] == "persistent"
    assert spot["InstanceInterruptionBehavior"] == "stop"
    assert params["InstanceInitiatedShutdownBehavior"] == "stop"
    assert params["NetworkInterfaces"][0]["AssociatePublicIpAddress"] is True
    assert params["NetworkInterfaces"][0]["SubnetId"] == "subnet-b"
    assert isinstance(params["UserData"], bytes)


def test_launch_falls_back_to_the_next_fractional_gpu_when_g6f_large_is_full() -> None:
    asr_spot._AMI_CACHE = None

    class _NoG6fLarge(_Client):
        def run_instances(self, **kwargs):
            if kwargs["InstanceType"] == "g6f.large":
                raise ClientError(
                    {"Error": {"Code": "InsufficientInstanceCapacity", "Message": "full"}},
                    "RunInstances",
                )
            if kwargs["InstanceType"] != "g6f.xlarge":
                raise ClientError(
                    {"Error": {"Code": "Unsupported", "Message": "no"}},
                    "RunInstances",
                )
            self.calls.append(kwargs)
            return {"Instances": [{"InstanceId": "i-small"}]}

    client = _NoG6fLarge()
    assert asr_spot._launch(client, _Settings()) == "i-small"
    assert [call["InstanceType"] for call in client.calls] == ["g6f.xlarge"]
    spot = client.calls[0]["InstanceMarketOptions"]
    assert spot["MarketType"] == "spot"
    assert "InstanceMarketOptions" in client.calls[0]


def test_launch_tries_another_eu_region_when_stockholm_has_no_gpu(monkeypatch) -> None:
    asr_spot._AMI_CACHE = None

    class _Full(_Client):
        def run_instances(self, **kwargs):
            raise ClientError(
                {"Error": {"Code": "InsufficientInstanceCapacity", "Message": "full"}},
                "RunInstances",
            )

    class _Ready(_Client):
        def run_instances(self, **kwargs):
            self.calls.append(kwargs)
            return {"Instances": [{"InstanceId": "i-ie"}]}

    ireland = _Ready()
    monkeypatch.setattr(
        asr_spot,
        "_other_region_targets",
        lambda _settings: [("eu-west-1", ireland, ["subnet-ie"], "sg-ie")],
    )
    assert asr_spot._launch(_Full(), _Settings()) == "i-ie"
    assert ireland.calls[0]["InstanceType"] == "g6f.large"
    assert ireland.calls[0]["NetworkInterfaces"][0]["SubnetId"] == "subnet-ie"
    assert ireland.calls[0]["NetworkInterfaces"][0]["Groups"] == ["sg-ie"]
    assert asr_spot._LAST_REGION == "eu-west-1"
    spot = ireland.calls[0]["InstanceMarketOptions"]
    assert spot["MarketType"] == "spot"


def test_a_gpu_outside_stockholm_is_reached_on_its_public_ip() -> None:
    assert asr_spot._reach_host({"PrivateIpAddress": "10.0.0.8"}) == "10.0.0.8"
    assert (
        asr_spot._reach_host(
            {
                "PrivateIpAddress": "10.1.0.4",
                "PublicIpAddress": "18.200.1.2",
                "_asr_region": "eu-west-1",
            }
        )
        == "18.200.1.2"
    )


def test_launch_stops_on_a_hard_error_without_trying_smaller_types() -> None:
    asr_spot._AMI_CACHE = None

    class _Denied(_Client):
        def run_instances(self, **kwargs):
            self.calls.append(kwargs)
            raise ClientError(
                {"Error": {"Code": "UnauthorizedOperation", "Message": "no"}},
                "RunInstances",
            )

    client = _Denied()
    assert asr_spot._launch(client, _Settings()) is None
    assert [call["InstanceType"] for call in client.calls] == ["g6f.large"]


def test_three_launch_failures_wait_then_try_again() -> None:
    now = datetime(2026, 6, 1, tzinfo=UTC)
    details = {"start_attempts": 3, "error": "InsufficientInstanceCapacity"}
    assert asr_spot._retry_blocked(details, now) is True
    assert asr_spot._retry_blocked(details, now + timedelta(seconds=30)) is True
    assert details["start_attempts"] == 3
    assert asr_spot._retry_blocked(details, now + timedelta(seconds=90)) is False
    assert details["start_attempts"] == 0
    assert "retry_after" not in details


def test_idle_window_is_fifteen_minutes() -> None:
    now = datetime(2026, 6, 1, tzinfo=UTC)
    assert asr_spot.ASR_IDLE_SECONDS == 15 * 60
    assert asr_spot.ASR_START_ATTEMPTS == 3
    assert asr_spot._idle_due(None, now) is False
    assert asr_spot._idle_due(now - timedelta(minutes=14), now) is False
    assert asr_spot._idle_due(now - timedelta(minutes=15), now) is True


class _Fleet:
    def __init__(self) -> None:
        self.state = "running"
        self.instance_id = "i-warm"
        self.stopped: list[str] = []
        self.started: list[str] = []
        self.terminated: list[str] = []


def _install_fleet(monkeypatch: pytest.MonkeyPatch, fleet: _Fleet) -> None:
    def tagged(_client):
        if not fleet.instance_id:
            return []
        ip = "10.0.0.8" if fleet.state == "running" else ""
        return [
            {
                "InstanceId": fleet.instance_id,
                "State": {"Name": fleet.state},
                "PrivateIpAddress": ip,
                "InstanceType": "g6f.large",
            }
        ]

    def by_id(_client, instance_id: str):
        rows = [row for row in tagged(_client) if row["InstanceId"] == instance_id]
        return rows[0] if rows else None

    def stop(_client, ids: list[str]) -> str:
        fleet.stopped.extend(ids)
        fleet.state = "stopped"
        return "stopped"

    def start(_client, instance_id: str) -> bool:
        fleet.started.append(instance_id)
        fleet.state = "pending"
        return True

    monkeypatch.setattr(asr_spot, "_client", lambda _settings: object())
    monkeypatch.setattr(asr_spot, "_tagged", tagged)
    monkeypatch.setattr(asr_spot, "_by_id", by_id)
    monkeypatch.setattr(asr_spot, "_stop", stop)
    monkeypatch.setattr(asr_spot, "_start", start)
    monkeypatch.setattr(asr_spot, "_terminate", lambda _c, ids: fleet.terminated.extend(ids))
    monkeypatch.setattr(asr_spot, "_launch", lambda _c, _s: "i-new")


@pytest.mark.asyncio
async def test_whisper_stays_through_the_idle_window_then_stops_and_restarts(
    client, ctx, monkeypatch: pytest.MonkeyPatch
) -> None:
    account = await register(client, email="asr-idle@example.com")
    fleet = _Fleet()
    _install_fleet(monkeypatch, fleet)
    settings = _Settings()

    async with ctx.db.system_tx() as session:
        session.add(
            StreamSession(
                id=uuid.uuid4(),
                organization_id=account.organization_id,
                status=StreamSessionStatus.LIVE,
                protocol=IngestProtocol.RTMP,
                processing_profile="standard",
            )
        )
        await session.flush()
        await asr_spot._reconcile(session, settings)
        node = await session.scalar(
            select(IngestNode).where(IngestNode.name == asr_spot.ASR_NODE_NAME)
        )
        assert node is not None
        assert node.instance_id == "i-warm"
        assert node.status is IngestNodeStatus.READY
        assert node.public_hostname == "10.0.0.8"
        assert fleet.started == []

    async with ctx.db.system_tx() as session:
        stream = (await session.scalars(select(StreamSession))).one()
        stream.status = StreamSessionStatus.COMPLETED
        await session.flush()
        monkeypatch.setattr(asr_spot, "_idle_due", lambda _since, _now: False)
        await asr_spot._reconcile(session, settings)
        node = await session.scalar(
            select(IngestNode).where(IngestNode.name == asr_spot.ASR_NODE_NAME)
        )
        assert node is not None
        assert node.status is IngestNodeStatus.READY
        assert node.instance_id == "i-warm"
        assert fleet.stopped == []
        assert node.details["idle_since"]

        monkeypatch.setattr(asr_spot, "_idle_due", lambda _since, _now: True)
        await asr_spot._reconcile(session, settings)
        await session.refresh(node)
        assert fleet.stopped == ["i-warm"]
        assert node.instance_id == "i-warm"
        assert node.public_hostname is None
        assert node.status is IngestNodeStatus.TERMINATED

        stream.status = StreamSessionStatus.LIVE
        await session.flush()
        await asr_spot._reconcile(session, settings)
        await session.refresh(node)
        assert fleet.started == ["i-warm"]
        assert node.status is IngestNodeStatus.STARTING
        assert node.instance_id == "i-warm"


@pytest.mark.asyncio
async def test_a_failed_model_load_retries_three_times_then_the_next_live(
    client, ctx, monkeypatch: pytest.MonkeyPatch
) -> None:
    account = await register(client, email="asr-fatal@example.com")
    fleet = _Fleet()
    _install_fleet(monkeypatch, fleet)
    settings = _Settings()

    async with ctx.db.system_tx() as session:
        session.add(
            StreamSession(
                id=uuid.uuid4(),
                organization_id=account.organization_id,
                status=StreamSessionStatus.LIVE,
                protocol=IngestProtocol.RTMP,
                processing_profile="standard",
            )
        )
        await session.flush()
        await asr_spot._reconcile(session, settings)
        node = await session.scalar(
            select(IngestNode).where(IngestNode.name == asr_spot.ASR_NODE_NAME)
        )
        assert node is not None
        asr_spot.apply_report(
            node,
            {
                "phase": "downloading",
                "progress": 40,
                "detail": "weights",
                "fatal": False,
                "lines": ["12:00:01 downloading 40 weights"],
            },
        )
        await session.flush()
        assert node.details["load_progress"] == 40

        for attempt in range(1, 4):
            fleet.state = "stopped"
            asr_spot.apply_report(
                node,
                {
                    "phase": "error",
                    "progress": 40,
                    "detail": "CUDA out of memory",
                    "fatal": True,
                    "lines": [f"12:00:0{attempt} error CUDA out of memory"],
                },
            )
            await session.flush()
            await asr_spot._reconcile(session, settings)
            await session.refresh(node)
            assert fleet.started == ["i-warm"] * attempt
            assert node.details["load_failures"] == attempt

        fleet.state = "stopped"
        fleet.started.clear()
        asr_spot.apply_report(
            node,
            {
                "phase": "error",
                "progress": 40,
                "detail": "CUDA out of memory",
                "fatal": True,
                "lines": ["12:00:09 error CUDA out of memory"],
            },
        )
        await session.flush()
        await asr_spot._reconcile(session, settings)
        await session.refresh(node)
        assert fleet.started == []
        assert node.status is IngestNodeStatus.TERMINATED
        assert node.details["log"] == ["12:00:09 error CUDA out of memory"]
        assert await asr_spot.current_url(session) == ""

        stream = (await session.scalars(select(StreamSession))).one()
        stream.status = StreamSessionStatus.COMPLETED
        await session.flush()
        await asr_spot._reconcile(session, settings)
        stream.status = StreamSessionStatus.LIVE
        await session.flush()
        fleet.state = "stopped"
        await asr_spot._reconcile(session, settings)
        await session.refresh(node)
        assert fleet.started == ["i-warm"]
        assert node.details["load_failures"] == 0
