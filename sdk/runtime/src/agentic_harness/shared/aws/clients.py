"""Explicit, cacheable AWS SDK client and resource construction."""

from __future__ import annotations

from enum import StrEnum
from functools import lru_cache
from typing import Any

from agentic_harness.shared.config import AwsEnvironment, client_kwargs


class RetryMode(StrEnum):
    """Supported botocore retry modes."""

    STANDARD = "standard"
    ADAPTIVE = "adaptive"


@lru_cache(maxsize=64)
def sdk_config(
    mode: RetryMode | None = None,
    max_attempts: int | None = None,
    *,
    total_max_attempts: int | None = None,
    connect_timeout: float | None = None,
    read_timeout: float | None = None,
):
    """Return a shared botocore configuration holding exactly the given options.

    ``client``/``resource`` own the defaults (standard retry, 5 attempts). Adaptive
    retry is opt-in because its request-rate token bucket must be scoped to the
    service's throttling resource rather than shared across unrelated resources.

    ``None`` omits the option, so botocore's own default (or the environment's
    ``AWS_RETRY_MODE``/``AWS_MAX_ATTEMPTS``) applies; it never means "no timeout".
    ``max_attempts`` counts retries, ``total_max_attempts`` counts the first call too.
    """

    from botocore.config import Config

    if max_attempts is not None and total_max_attempts is not None:
        raise ValueError("pass max_attempts or total_max_attempts, not both")
    retries = {
        key: value
        for key, value in (
            ("max_attempts", max_attempts),
            ("total_max_attempts", total_max_attempts),
            ("mode", None if mode is None else RetryMode(mode).value),
        )
        if value is not None
    }
    options: dict[str, Any] = {
        key: value
        for key, value in (("connect_timeout", connect_timeout), ("read_timeout", read_timeout))
        if value is not None
    }
    if retries:
        options["retries"] = retries
    return Config(**options)


def _environment_key(environment: str | AwsEnvironment | Any) -> tuple[str, str | None]:
    if not isinstance(environment, (str, AwsEnvironment)) and hasattr(environment, "region"):
        return str(environment.region), getattr(environment, "endpoint_url", None)
    kwargs = client_kwargs(environment)
    return str(kwargs["region_name"]), kwargs.get("endpoint_url")


@lru_cache(maxsize=64)
def _cached_client(
    service_name: str,
    region_name: str,
    endpoint_url: str | None,
    mode: RetryMode,
    max_attempts: int,
    throttle_scope: str | None,
) -> Any:
    import boto3

    # throttle_scope deliberately participates in the cache key. It is not sent
    # to boto3; it prevents adaptive clients for distinct quota resources from
    # sharing one request-rate token bucket.
    _ = throttle_scope
    return boto3.client(
        service_name,
        region_name=region_name,
        endpoint_url=endpoint_url,
        config=sdk_config(mode, max_attempts),
    )


@lru_cache(maxsize=32)
def _cached_resource(
    service_name: str,
    region_name: str,
    endpoint_url: str | None,
    mode: RetryMode,
    max_attempts: int,
    throttle_scope: str | None,
) -> Any:
    import boto3

    _ = throttle_scope
    return boto3.resource(
        service_name,
        region_name=region_name,
        endpoint_url=endpoint_url,
        config=sdk_config(mode, max_attempts),
    )


def client(
    service_name: str,
    environment: str | AwsEnvironment,
    *,
    retry_mode: RetryMode = RetryMode.STANDARD,
    max_attempts: int = 5,
    throttle_scope: str | None = None,
) -> Any:
    """Return a cached AWS client for an explicit environment and retry scope."""

    if retry_mode is RetryMode.ADAPTIVE and not throttle_scope:
        raise ValueError("adaptive retry requires an explicit throttle_scope")
    region_name, endpoint_url = _environment_key(environment)
    return _cached_client(
        service_name,
        region_name,
        endpoint_url,
        retry_mode,
        max_attempts,
        throttle_scope,
    )


def resource(
    service_name: str,
    environment: str | AwsEnvironment,
    *,
    retry_mode: RetryMode = RetryMode.STANDARD,
    max_attempts: int = 5,
    throttle_scope: str | None = None,
) -> Any:
    """Return a cached AWS resource for an explicit environment and retry scope."""

    if retry_mode is RetryMode.ADAPTIVE and not throttle_scope:
        raise ValueError("adaptive retry requires an explicit throttle_scope")
    region_name, endpoint_url = _environment_key(environment)
    return _cached_resource(
        service_name,
        region_name,
        endpoint_url,
        retry_mode,
        max_attempts,
        throttle_scope,
    )


__all__ = ["RetryMode", "client", "resource", "sdk_config"]
