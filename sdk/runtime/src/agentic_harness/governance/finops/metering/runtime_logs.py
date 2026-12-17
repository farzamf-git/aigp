"""Decode AgentCore Runtime vended ``USAGE_LOGS`` without provider coupling."""

from __future__ import annotations

import base64
import gzip
import json
from collections.abc import Callable, Iterable, Mapping
from typing import Any

from agentic_harness.governance.finops.contracts.models import (
    AgentCoreAttribution,
    AgentCoreComputeType,
    AgentCorePlatformVersion,
)

_USAGE_FIELDS = frozenset(
    {
        "agent.runtime.vcpu.hours.used",
        "agent.runtime.memory.gb_hours.used",
        # Compatibility aliases accepted from older forwarding adapters.
        "agent.runtime.vcpu.seconds.used",
        "agent.runtime.memory.gb_seconds.used",
        "vcpu.hours",
        "memory.gb_hours",
        "elapsed_time_seconds",
    }
)


def _json_object(value: Any) -> dict[str, Any] | None:
    if isinstance(value, Mapping):
        return {str(key): item for key, item in value.items()}
    if not isinstance(value, str):
        return None
    try:
        decoded = json.loads(value)
    except (TypeError, ValueError):
        return None
    return _json_object(decoded)


def _messages(event: Mapping[str, Any]) -> Iterable[dict[str, Any]]:
    awslogs = event.get("awslogs")
    if isinstance(awslogs, Mapping) and awslogs.get("data"):
        payload = gzip.decompress(base64.b64decode(str(awslogs["data"])))
        envelope = _json_object(payload.decode("utf-8")) or {}
        for item in envelope.get("logEvents", ()):
            if isinstance(item, Mapping):
                message = _json_object(item.get("message"))
                if message is not None:
                    yield message
        return
    for item in event.get("records", ()):
        if not isinstance(item, Mapping):
            continue
        encoded = item.get("data")
        if encoded:
            message = _json_object(base64.b64decode(str(encoded)).decode("utf-8"))
        else:
            message = _json_object(item.get("message") or item)
        if message is not None:
            yield message


def _value(record: Mapping[str, Any], *keys: str) -> Any:
    for key in keys:
        value = record.get(key)
        if value not in (None, ""):
            return value
    return None


def parse_agentcore_runtime_usage_logs(
    event: Mapping[str, Any],
    *,
    inventory_resolver: Callable[[str], AgentCoreAttribution | None] | None = None,
) -> tuple[tuple[dict[str, Any], AgentCoreAttribution], ...]:
    """Return validated usage records and immutable Runtime attribution.

    The parser accepts CloudWatch Logs subscription envelopes and Firehose test
    envelopes. It supports the flattened OpenTelemetry attribute names emitted
    by AgentCore and a nested ``body`` object used by log-forwarding adapters.
    Non-usage records are ignored; malformed usage records fail closed.
    """

    parsed: list[tuple[dict[str, Any], AgentCoreAttribution]] = []
    for message in _messages(event):
        body = _json_object(message.get("body")) or {}
        resource = _json_object(message.get("resource")) or {}
        resource_attributes = _json_object(resource.get("attributes")) or {}
        attributes = _json_object(message.get("attributes")) or {}
        record = {**resource_attributes, **attributes, **message, **body}
        log_type = str(
            _value(
                record,
                "type",
                "log.type",
                "log_type",
                "aws.log.type",
                "agent.runtime.log.type",
            )
            or ""
        ).upper()
        if log_type != "USAGE_LOGS" and not (_USAGE_FIELDS & set(record)):
            continue
        runtime_arn = _value(
            record,
            "resource_arn",
            "aws.resource.arn",
            "agent.runtime.arn",
        )
        if not runtime_arn:
            raise ValueError("AgentCore USAGE_LOGS record is missing resource_arn")
        attribution = (
            inventory_resolver(str(runtime_arn)) if inventory_resolver is not None else None
        )
        if attribution is None:
            platform = _value(
                record,
                "agent.runtime.platform_version",
                "platformVersion",
                "platform_version",
            )
            compute = _value(
                record,
                "agent.runtime.compute_type",
                "compute_type",
            )
            attribution = AgentCoreAttribution(
                aws_account_id=_value(record, "account.id", "aws.account.id"),
                aws_region=_value(
                    record,
                    "region",
                    "cloud.region",
                    "aws.region",
                ),
                runtime_arn=str(runtime_arn),
                runtime_version=(
                    str(_value(record, "agent.runtime.version", "runtime_version"))
                    if _value(record, "agent.runtime.version", "runtime_version")
                    else None
                ),
                runtime_endpoint=(
                    str(_value(record, "agent.runtime.endpoint", "runtime_endpoint"))
                    if _value(record, "agent.runtime.endpoint", "runtime_endpoint")
                    else None
                ),
                platform_version=(
                    AgentCorePlatformVersion(str(platform).upper()) if platform else None
                ),
                compute_type=(AgentCoreComputeType(str(compute).lower()) if compute else None),
            )
        parsed.append((record, attribution))
    return tuple(parsed)


__all__ = ["parse_agentcore_runtime_usage_logs"]
