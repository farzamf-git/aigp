"""Secure Temporal connection assembly with lazy optional imports."""

from __future__ import annotations

from agentic_harness.execution.durable.backends.temporal.security import (
    data_converter,
    rpc_metadata,
    tls_config,
)
from agentic_harness.shared.config import AwsEnvironment


def connect_kwargs(
    region: str | AwsEnvironment,
    *,
    namespace: str = "default",
    server_ca_secret: str | None = None,
    client_cert_secret: str | None = None,
    client_key_secret: str | None = None,
    server_name: str | None = None,
    codec_key_secret: str | None = None,
    auth_token_secret: str | None = None,
) -> dict:
    kwargs: dict = {"namespace": namespace}
    tls = tls_config(
        region,
        server_ca_secret=server_ca_secret,
        client_cert_secret=client_cert_secret,
        client_key_secret=client_key_secret,
        server_name=server_name,
    )
    if tls is not None:
        kwargs["tls"] = tls
    converter = data_converter(region, codec_key_secret)
    if converter is not None:
        kwargs["data_converter"] = converter
    metadata = rpc_metadata(region, auth_token_secret=auth_token_secret)
    if metadata:
        kwargs["rpc_metadata"] = metadata
    return kwargs


def tracing_interceptors(*, enabled: bool = True) -> list:
    if not enabled:
        return []
    try:
        from temporalio.contrib.opentelemetry import TracingInterceptor

        return [TracingInterceptor()]
    except Exception:  # noqa: BLE001 - optional integration
        return []


__all__ = ["connect_kwargs", "tracing_interceptors"]
