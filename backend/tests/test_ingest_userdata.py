"""EC2 user-data must stay under both RunInstances size limits."""

from __future__ import annotations

import base64
import gzip

from botocore.exceptions import ClientError
from botocore.handlers import base64_encode_user_data

from app.services.ingest_launcher import USER_DATA_GZIP_LIMIT, AwsSpotLauncher


def _split_boot_bundle(text: str) -> tuple[str, str]:
    """Same A/O line markers the spot's awk uses."""
    agent: list[str] = []
    onbox: list[str] = []
    dest: list[str] | None = None
    for line in text.splitlines(keepends=True):
        if line == "A\n":
            dest = agent
            continue
        if line == "O\n":
            dest = onbox
            continue
        if dest is not None:
            dest.append(line)
    return "".join(agent), "".join(onbox)


class _Secret:
    def __init__(self, value: str) -> None:
        self._value = value

    def get_secret_value(self) -> str:
        return self._value


def test_user_data_is_gzipped_and_never_uploaded() -> None:
    launcher = AwsSpotLauncher.__new__(AwsSpotLauncher)

    class _Settings:
        s3_bucket = "stream-clip"
        s3_region = "eu-north-1"
        ingest_ec2_region = "eu-north-1"
        ingest_api_auth_url = "https://streamclip.fr/api/v1/ingest/hooks/auth"
        ingest_api_event_url = "https://streamclip.fr/api/v1/ingest/hooks/event"
        ingest_hook_secret = _Secret("hook-" + "a" * 40)
        asr_provider = "whisper"
        asr_api_key = _Secret("")
        asr_base_url = ""
        asr_model = "Systran/faster-whisper-large-v3-turbo"
        bedrock_region = "eu-north-1a"
        bedrock_model = "global.openai.gpt-6-luna"

    launcher._settings = _Settings()
    blob = launcher._user_data_gzip(
        mode="watch",
        channel="xqc",
        watch_path="live/testhost12",
        stream_url="https://twitch.tv/xqc",
        rewind_url="https://www.twitch.tv/videos/123",
        platform="twitch",
    )
    script = gzip.decompress(blob).decode()

    assert blob[:2] == b"\x1f\x8b"
    assert len(blob) <= USER_DATA_GZIP_LIMIT
    assert len(blob) <= 16384
    # Headroom: the embedded agent used to land a few bytes over this cap.
    assert len(blob) <= 12000
    # Production shape that overflowed the cap (Twitch login + slot path + VOD).
    tight = launcher._user_data_gzip(
        mode="watch",
        channel="squeezie",
        watch_path="live/tygCkrp9SQPs/2",
        stream_url="https://twitch.tv/squeezie",
        rewind_url="https://www.twitch.tv/videos/2954073605",
        platform="twitch",
    )
    assert len(tight) <= USER_DATA_GZIP_LIMIT
    assert len(tight) <= 12000
    assert b"REWIND_URL=" in gzip.decompress(tight)
    params = {"UserData": blob}
    base64_encode_user_data(params)
    encoded = params["UserData"].encode("ascii")
    assert len(encoded) <= 25600
    assert base64.b64decode(encoded) == blob
    assert "tmp/boot/" not in script
    assert "BOOT_PREFIX" not in script
    assert "aws s3 cp" not in script.split("cat > /etc/streamclip/agent.env", 1)[0]
    assert "HOOK=" in script
    assert "MODE=" in script
    assert "streamlink" in script
    assert "--ignore-installed streamlink" in script
    assert "--hls-live-restart" in script
    assert "rtmp://127.0.0.1:1935/$WATCH_PATH" in script
    assert "WATCH_PATH=" in script
    assert "boot-code?compact=" in script
    assert "SYSTEM_PROMPT" not in script
    bundle = gzip.decompress(launcher.boot_bundle_gzip(compact=True)).decode()
    agent_src, onbox_src = _split_boot_bundle(bundle)
    assert "no echo" in onbox_src
    assert '"x":1' in onbox_src and '"y":1' in onbox_src
    start = onbox_src.index("SYSTEM_PROMPT")
    prompt = onbox_src[start : onbox_src.index("def _log", start)]
    assert "1400" not in prompt
    assert "payoff" in prompt
    assert "asleep" in prompt
    assert "30s" in prompt
    assert "first KO" not in prompt
    assert "last fight" not in prompt
    assert "peak_ms" in prompt
    compile(agent_src, "a.py", "exec")
    compile(onbox_src, "onbox.py", "exec")
    assert "publisher_disconnect" in script
    assert "seg_${SAFE}.pid" in script
    assert "AWS_DEFAULT_REGION=eu-north-1" in script
    # Default Bedrock region/model stay out of agent.env (hardcoded in onbox).
    env_block = script.split("cat > /etc/streamclip/agent.env", 1)[1].split("\nE\n", 1)[0]
    assert "BEDROCK_REGION=" not in env_block
    assert "BEDROCK_MODEL=" not in env_block
    assert not hasattr(launcher, "_publish_boot_bundle")
    agent = launcher._packed_agent_source()
    onbox = launcher._packed_onbox_source()
    assert "class Handler" in agent
    assert "def _supervise_loops" in agent
    assert "def _render_html" in agent
    compile(agent, "agent.py", "exec")
    compile(onbox, "onbox.py", "exec")
    assert "/asr" in onbox
    assert "_transcribe_aws" in onbox
    assert "_transcribe_spot" in onbox
    assert "start_transcription_job" in onbox
    assert "def _supervise_loops" in agent


def test_user_data_fits_the_live_vercel_watch_shape() -> None:
    """The shape that failed RunInstances: long API host, random hook, VOD url."""
    launcher = AwsSpotLauncher.__new__(AwsSpotLauncher)

    class _Settings:
        s3_bucket = "stream-clip"
        s3_region = "eu-north-1"
        ingest_ec2_region = "eu-north-1"
        ingest_api_auth_url = "https://streamclip-phi.vercel.app/api/v1/ingest/hooks/auth"
        ingest_api_event_url = "https://streamclip-phi.vercel.app/api/v1/ingest/hooks/event"
        ingest_hook_secret = _Secret("k7Qx9Lm2pV8nR4wT6yU1aB3cD5eF0gH" * 2)
        asr_provider = "whisper"
        asr_api_key = _Secret("")
        asr_base_url = ""
        asr_model = "Systran/faster-whisper-large-v3-turbo"
        bedrock_region = "eu-north-1"
        bedrock_model = "global.openai.gpt-6-luna"

    launcher._settings = _Settings()
    for channel in ("xqc", "gotaga", "kamet0", "squeezie"):
        blob = launcher._user_data_gzip(
            mode="watch",
            channel=channel,
            watch_path=f"live/tygCkrp9SQPs/{channel}",
            stream_url=f"https://twitch.tv/{channel}",
            rewind_url="https://www.twitch.tv/videos/2957421219",
            platform="twitch",
        )
        assert len(blob) <= 12000, (channel, len(blob))
        script = gzip.decompress(blob).decode()
        assert "REWIND_URL=" in script
        assert "boot-code?compact=" in script


def test_user_data_fits_long_non_twitch_urls() -> None:
    launcher = AwsSpotLauncher.__new__(AwsSpotLauncher)

    class _Settings:
        s3_bucket = "stream-clip"
        s3_region = "eu-north-1"
        ingest_ec2_region = "eu-north-1"
        ingest_api_auth_url = "https://streamclip.fr/api/v1/ingest/hooks/auth"
        ingest_api_event_url = "https://streamclip.fr/api/v1/ingest/hooks/event"
        ingest_hook_secret = _Secret("hook-" + "a" * 64)
        asr_provider = "whisper"
        asr_api_key = _Secret("")
        asr_base_url = ""
        asr_model = "Systran/faster-whisper-large-v3-turbo"
        bedrock_region = "eu-north-1a"
        bedrock_model = "global.openai.gpt-6-luna"

    launcher._settings = _Settings()
    cases = [
        ("kick", "some_long_kick_user", "https://kick.com/some_long_kick_user"),
        (
            "youtube",
            "LongYouTubeHandleHere",
            "https://www.youtube.com/@LongYouTubeHandleHere/live",
        ),
        (
            "tiktok",
            "tiktokuser_name.xx",
            "https://www.tiktok.com/@tiktokuser_name.xx/live",
        ),
    ]
    for platform, channel, url in cases:
        blob = launcher._user_data_gzip(
            mode="watch",
            channel=channel,
            watch_path="live/01a1ec4f7c5b748d",
            stream_url=url,
            rewind_url="",
            platform=platform,
        )
        assert len(blob) <= USER_DATA_GZIP_LIMIT, (platform, len(blob))
        assert len(blob) <= 16384


def test_dedicated_launch_stays_on_spot_when_every_zone_is_full() -> None:
    launcher = AwsSpotLauncher.__new__(AwsSpotLauncher)
    launcher._candidate_subnets = lambda _client, _primary: ["subnet-a", "subnet-b"]

    class _Full:
        def __init__(self) -> None:
            self.calls: list[dict] = []

        def run_instances(self, **kwargs):
            self.calls.append(kwargs)
            raise ClientError(
                {"Error": {"Code": "InsufficientInstanceCapacity", "Message": "full"}},
                "RunInstances",
            )

    client = _Full()
    try:
        launcher._run_instances_with_failover(
            client,
            {"NetworkInterfaces": [{"DeviceIndex": 0, "SubnetId": "subnet-a"}]},
        )
    except ClientError as exc:
        assert exc.response["Error"]["Code"] == "InsufficientInstanceCapacity"
    else:
        raise AssertionError("on-demand fallback launched an instance")
    assert len(client.calls) == 2 * len(launcher._spot_instance_types("t4g.medium"))
    assert all(
        call["InstanceMarketOptions"]["MarketType"] == "spot" for call in client.calls
    )
    assert {call["InstanceType"] for call in client.calls} >= {
        "t4g.medium",
        "t4g.large",
        "m7g.large",
    }
    for call in client.calls:
        family = call["InstanceType"].split(".", 1)[0]
        if family in {"t2", "t3", "t3a", "t4g"}:
            assert call["CreditSpecification"] == {"CpuCredits": "standard"}
        else:
            assert "CreditSpecification" not in call


def test_spot_uses_another_graviton_type_when_medium_is_full() -> None:
    launcher = AwsSpotLauncher.__new__(AwsSpotLauncher)
    launcher._candidate_subnets = lambda _client, _primary: ["subnet-a"]

    class _MediumFull:
        def __init__(self) -> None:
            self.calls: list[dict] = []

        def run_instances(self, **kwargs):
            self.calls.append(kwargs)
            if kwargs["InstanceType"] == "t4g.medium":
                raise ClientError(
                    {"Error": {"Code": "InsufficientInstanceCapacity", "Message": "full"}},
                    "RunInstances",
                )
            return {"Instances": [{"InstanceId": "i-fallback"}]}

    client = _MediumFull()
    response = launcher._run_instances_with_failover(
        client,
        {
            "InstanceType": "t4g.medium",
            "NetworkInterfaces": [{"DeviceIndex": 0, "SubnetId": "subnet-a"}],
        },
    )
    assert response["Instances"][0]["InstanceId"] == "i-fallback"
    assert client.calls[-1]["InstanceType"] == "t4g.large"
    assert client.calls[-1]["CreditSpecification"] == {"CpuCredits": "standard"}
    assert all(
        call["InstanceMarketOptions"]["MarketType"] == "spot" for call in client.calls
    )
