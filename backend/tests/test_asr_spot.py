"""The shared Whisper spot is spot-only and stays inside the user-data cap."""

from __future__ import annotations

import base64
import gzip

from botocore.exceptions import ClientError
from botocore.handlers import base64_encode_user_data

from app.services import asr_spot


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
    assert "s3 cp" not in script
    assert "HOOK=" in script
    server = asr_spot._asr_server_source()
    compile(server, "streamclip-asr.py", "exec")


def test_launch_is_a_g6f_spot_and_does_not_fall_back_to_on_demand() -> None:
    asr_spot._AMI_CACHE = None
    client = _Client()
    instance_id = asr_spot._launch(client, _Settings())

    assert instance_id == "i-asr"
    assert len(client.calls) == 1
    params = client.calls[0]
    assert params["InstanceType"] == "g6f.large"
    assert params["InstanceMarketOptions"]["MarketType"] == "spot"
    assert params["NetworkInterfaces"][0]["AssociatePublicIpAddress"] is True
    assert params["NetworkInterfaces"][0]["SubnetId"] == "subnet-b"
    assert isinstance(params["UserData"], bytes)
