"""Bounded resume of CloudFormation calls after a transient endpoint failure, and ElastiCache ownership capture."""

from __future__ import annotations

import boto3
import pytest
from botocore.exceptions import EndpointConnectionError

from agentic_harness_delivery.deployment.console import StepError
from agentic_harness_delivery.deployment.teardown import ResourceSweeper
from agentic_harness_testing.aws_shapes import shaped


def test_transient_cloudformation_endpoint_failure_resumes_same_operation(
    monkeypatch,
) -> None:
    sleeps: list[float] = []
    attempts = 0

    def operation() -> str:
        nonlocal attempts
        attempts += 1
        if attempts == 1:
            raise EndpointConnectionError(
                endpoint_url="https://cloudformation.us-west-2.amazonaws.com/"
            )
        return "complete"

    monkeypatch.setattr(
        "agentic_harness_delivery.deployment.teardown.time.sleep",
        sleeps.append,
    )

    result = ResourceSweeper._retry_transient_cloudformation_endpoint(
        operation,
        operation="wait for stack deletion",
    )

    assert result == "complete"
    assert attempts == 2
    assert sleeps == [2.0]


def test_transient_cloudformation_endpoint_failure_is_bounded(monkeypatch) -> None:
    sleeps: list[float] = []
    attempts = 0

    def operation() -> None:
        nonlocal attempts
        attempts += 1
        raise EndpointConnectionError(
            endpoint_url="https://cloudformation.us-west-2.amazonaws.com/"
        )

    monkeypatch.setattr(
        "agentic_harness_delivery.deployment.teardown.time.sleep",
        sleeps.append,
    )

    with pytest.raises(EndpointConnectionError):
        ResourceSweeper._retry_transient_cloudformation_endpoint(
            operation,
            operation="wait for stack deletion",
        )

    assert attempts == 4
    assert sleeps == [2.0, 5.0, 10.0]


class _MissingReplicationGroup(Exception):
    pass


@shaped("elasticache")
class _ElastiCache:
    class exceptions:
        ReplicationGroupNotFoundFault = _MissingReplicationGroup

    def describe_replication_groups(self, **_kwargs):
        raise _MissingReplicationGroup


def test_elasticache_ownership_capture_can_resume_after_prior_deletion(
    monkeypatch,
) -> None:
    monkeypatch.setattr(
        boto3,
        "client",
        lambda service, **_kwargs: _ElastiCache()
        if service == "elasticache"
        else pytest.fail(f"unexpected service: {service}"),
    )

    assert (
        ResourceSweeper("example-agent").capture_elasticache_ownership(
            "example-agent-semantic",
            "us-west-2",
            missing_ok=True,
        )
        is None
    )


def test_elasticache_ownership_capture_remains_strict_by_default(
    monkeypatch,
) -> None:
    monkeypatch.setattr(
        boto3,
        "client",
        lambda service, **_kwargs: _ElastiCache()
        if service == "elasticache"
        else pytest.fail(f"unexpected service: {service}"),
    )

    with pytest.raises(StepError, match="is not present"):
        ResourceSweeper("example-agent").capture_elasticache_ownership(
            "example-agent-semantic",
            "us-west-2",
        )
