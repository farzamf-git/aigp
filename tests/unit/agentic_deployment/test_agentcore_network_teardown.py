"""Tests for provider-aware CloudFormation network teardown barriers."""

from __future__ import annotations

from agentic_harness_delivery.deployment.teardown import ResourceSweeper
from agentic_harness_testing.aws_shapes import shaped


class _Clock:
    def __init__(self) -> None:
        self.now = 0.0

    def __call__(self) -> float:
        return self.now

    def sleep(self, seconds: float) -> None:
        self.now += seconds


@shaped("ec2")
class _Ec2:
    def __init__(self, interfaces: list[list[dict[str, object]]]) -> None:
        self._interfaces = interfaces
        self.calls = 0

    def describe_network_interfaces(self, **_kwargs) -> dict[str, object]:
        index = min(self.calls, len(self._interfaces) - 1)
        self.calls += 1
        return {"NetworkInterfaces": self._interfaces[index]}


def _failed_subnet() -> list[dict[str, str]]:
    return [
        {
            "PhysicalResourceId": "subnet-project-private-a",
            "ResourceStatus": "DELETE_FAILED",
            "ResourceType": "AWS::EC2::Subnet",
        }
    ]


def test_agentcore_eni_extends_wait_beyond_generic_network_timeout(monkeypatch) -> None:
    sweeper = ResourceSweeper("project")
    monkeypatch.setattr(sweeper, "_stack_resources", lambda *_args, **_kwargs: _failed_subnet())
    clock = _Clock()
    agentcore_eni = {
        "NetworkInterfaceId": "eni-agentcore",
        "InterfaceType": "agentic_ai",
        "TagSet": [{"Key": "AmazonBedrockAgentCoreManaged", "Value": "true"}],
    }
    ec2 = _Ec2([[agentcore_eni]] * 5 + [[]])

    released = sweeper._wait_for_retryable_network_stack_dependencies(
        object(),
        "project-network",
        "us-west-2",
        interval_seconds=400,
        _ec2_client=ec2,
        _clock=clock,
        _sleeper=clock.sleep,
    )

    assert released == ["subnet-project-private-a"]
    assert clock.now > 600


def test_non_agentcore_eni_keeps_generic_network_timeout(monkeypatch) -> None:
    sweeper = ResourceSweeper("project")
    monkeypatch.setattr(sweeper, "_stack_resources", lambda *_args, **_kwargs: _failed_subnet())
    clock = _Clock()
    ec2 = _Ec2([[{"NetworkInterfaceId": "eni-other", "InterfaceType": "interface"}]])

    released = sweeper._wait_for_retryable_network_stack_dependencies(
        object(),
        "project-network",
        "us-west-2",
        interval_seconds=400,
        _ec2_client=ec2,
        _clock=clock,
        _sleeper=clock.sleep,
    )

    assert released == []
    assert clock.now >= 600
