"""Tests for the reusable AWS SDK client foundation."""

from __future__ import annotations

import pytest

import agentic_harness.shared.aws.clients as clients
from agentic_harness.shared.aws import RetryMode
from agentic_harness.shared.config import AwsEnvironment


@pytest.fixture(autouse=True)
def clear_client_caches():
    clients._cached_client.cache_clear()
    clients._cached_resource.cache_clear()
    clients.sdk_config.cache_clear()
    yield
    clients._cached_client.cache_clear()
    clients._cached_resource.cache_clear()
    clients.sdk_config.cache_clear()


def test_standard_clients_are_cached_by_explicit_environment(monkeypatch) -> None:
    calls = []
    monkeypatch.setattr(
        "boto3.client",
        lambda service_name, **kwargs: calls.append((service_name, kwargs)) or object(),
    )
    environment = AwsEnvironment(
        region="us-east-1",
        endpoint_url="https://vpce.example.test",
    )

    first = clients.client("s3", environment)
    second = clients.client("s3", environment)

    assert first is second
    assert len(calls) == 1
    assert calls[0][1]["region_name"] == "us-east-1"
    assert calls[0][1]["endpoint_url"] == "https://vpce.example.test"
    assert calls[0][1]["config"].retries["mode"] == "standard"


def test_adaptive_retry_requires_and_isolates_throttle_scope(monkeypatch) -> None:
    created = []
    monkeypatch.setattr(
        "boto3.client",
        lambda _service_name, **_kwargs: created.append(object()) or created[-1],
    )

    with pytest.raises(ValueError, match="throttle_scope"):
        clients.client("bedrock-runtime", "us-east-1", retry_mode=RetryMode.ADAPTIVE)

    first = clients.client(
        "bedrock-runtime",
        "us-east-1",
        retry_mode=RetryMode.ADAPTIVE,
        throttle_scope="model:a",
    )
    second = clients.client(
        "bedrock-runtime",
        "us-east-1",
        retry_mode=RetryMode.ADAPTIVE,
        throttle_scope="model:b",
    )

    assert first is not second
    assert len(created) == 2


def test_resources_share_retry_contract_without_sharing_throttle_scopes(monkeypatch) -> None:
    created = []
    monkeypatch.setattr(
        "boto3.resource",
        lambda _service_name, **kwargs: created.append(kwargs) or object(),
    )

    first = clients.resource(
        "dynamodb",
        "us-west-2",
        retry_mode=RetryMode.ADAPTIVE,
        throttle_scope="table:a",
    )
    second = clients.resource(
        "dynamodb",
        "us-west-2",
        retry_mode=RetryMode.ADAPTIVE,
        throttle_scope="table:b",
    )

    assert first is not second
    assert [item["config"].retries["mode"] for item in created] == ["adaptive", "adaptive"]


@pytest.mark.parametrize(
    ("kwargs", "expected"),
    [
        ({}, {}),
        ((RetryMode.STANDARD, 5), {"retries": {"max_attempts": 5, "mode": "standard"}}),
        (
            {"connect_timeout": 3, "read_timeout": 5},
            {"connect_timeout": 3, "read_timeout": 5},
        ),
        (
            {"max_attempts": 0, "connect_timeout": 2, "read_timeout": 5},
            {"connect_timeout": 2, "read_timeout": 5, "retries": {"max_attempts": 0}},
        ),
        (
            {"mode": RetryMode.ADAPTIVE, "total_max_attempts": 3, "read_timeout": 5},
            {"read_timeout": 5, "retries": {"total_max_attempts": 3, "mode": "adaptive"}},
        ),
    ],
)
def test_sdk_config_sets_only_the_given_options(kwargs, expected) -> None:
    from botocore.config import Config

    config = clients.sdk_config(*kwargs) if isinstance(kwargs, tuple) else clients.sdk_config(**kwargs)
    hand_built = Config(**expected)

    # None omits the option: botocore keeps its default and never sees None.
    assert config._user_provided_options == hand_built._user_provided_options
    assert (config.connect_timeout, config.read_timeout, config.retries) == (
        hand_built.connect_timeout,
        hand_built.read_timeout,
        hand_built.retries,
    )


def test_sdk_config_refuses_both_attempt_counts() -> None:
    with pytest.raises(ValueError, match="not both"):
        clients.sdk_config(max_attempts=2, total_max_attempts=2)
