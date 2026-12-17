"""Default safe policies and injectable policy protocols."""

from __future__ import annotations

from collections.abc import Mapping
from typing import Any, Protocol

from agentic_harness.shared.observability.instrumentation.models import (
    AttributePolicy,
    MetricDefinition,
    OperationDefinition,
    TelemetryRecord,
    TelemetryValue,
)


class Redactor(Protocol):
    """Transforms or drops one attribute/content value."""

    def __call__(self, key: str, value: Any) -> TelemetryValue | None: ...


class AttributeEnricher(Protocol):
    """Adds host-owned, non-sensitive attributes to an operation."""

    def __call__(
        self,
        operation: OperationDefinition,
        attributes: Mapping[str, TelemetryValue],
    ) -> Mapping[str, Any]: ...


class MetricDimensionPolicy(Protocol):
    """Filters metric dimensions before recording."""

    def __call__(
        self,
        metric: MetricDefinition,
        attributes: Mapping[str, Any],
    ) -> Mapping[str, Any]: ...


class TelemetryRecorder(Protocol):
    """Receives normalized records independently of an OTel SDK/exporter."""

    def record(self, record: TelemetryRecord) -> None: ...


class DefaultRedactor:
    """Drops sensitive generic attributes and bounds scalar values."""

    def __init__(self, policy: AttributePolicy) -> None:
        self._policy = policy

    def __call__(self, key: str, value: Any) -> TelemetryValue | None:
        normalized_key = key.lower()
        if normalized_key.startswith("agentic.content."):
            return "[REDACTED]"
        if any(fragment in normalized_key for fragment in self._policy.denied_key_fragments):
            return None
        if isinstance(value, bool):
            return value
        if isinstance(value, (int, float)):
            return value
        if isinstance(value, str):
            return value[: self._policy.max_value_length]
        return None


class DefaultMetricDimensionPolicy:
    """Allows only declared, bounded, low-cardinality scalar dimensions."""

    def __init__(self, policy: AttributePolicy) -> None:
        self._policy = policy

    def __call__(
        self,
        metric: MetricDefinition,
        attributes: Mapping[str, Any],
    ) -> Mapping[str, Any]:
        dimensions: dict[str, Any] = {}
        for key in sorted(metric.allowed_dimensions):
            if len(dimensions) >= metric.max_dimensions:
                break
            if key not in attributes:
                continue
            normalized_key = key.lower()
            unsafe = self._policy.denied_key_fragments + self._policy.high_cardinality_key_fragments
            if any(fragment in normalized_key for fragment in unsafe):
                continue
            dimensions[key] = attributes[key]
        return dimensions
