"""Compatibility facade for instrumentation models.

New code should import from :mod:`agentic_harness.shared.observability.instrumentation.models`.
"""

from agentic_harness.shared.observability.instrumentation.models import (
    AttributePolicy,
    ContentCaptureMode,
    ContentCapturePolicy,
    ContentKind,
    CorrelationContext,
    EventDefinition,
    EventSeverity,
    InstrumentationConfig,
    MetricDefinition,
    MetricKind,
    OperationDefinition,
    OperationKind,
    SpanRole,
    TelemetryRecord,
    TelemetryRecordKind,
    TelemetryValue,
    content_size,
)

__all__ = [
    "AttributePolicy",
    "ContentCaptureMode",
    "ContentCapturePolicy",
    "ContentKind",
    "CorrelationContext",
    "EventDefinition",
    "EventSeverity",
    "InstrumentationConfig",
    "MetricDefinition",
    "MetricKind",
    "OperationDefinition",
    "OperationKind",
    "SpanRole",
    "TelemetryRecord",
    "TelemetryRecordKind",
    "TelemetryValue",
    "content_size",
]
