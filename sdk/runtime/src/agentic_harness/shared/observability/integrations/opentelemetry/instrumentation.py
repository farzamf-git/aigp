"""Exporter-neutral, fail-open OpenTelemetry API integration."""

from __future__ import annotations

import logging
import sys
from collections.abc import Iterator, Mapping
from contextlib import AbstractContextManager, contextmanager
from typing import Any

from opentelemetry import metrics, trace
from opentelemetry.metrics import Meter
from opentelemetry.trace import Span, SpanKind, Status, StatusCode, Tracer

from agentic_harness.shared.observability.context.correlation import (
    current_correlation,
    trace_log_correlation,
)
from agentic_harness.shared.observability.context.identity import current_identity_evidence
from agentic_harness.shared.observability.context.journey import current_journey
from agentic_harness.shared.observability.instrumentation.models import (
    ContentCaptureMode,
    ContentKind,
    EventDefinition,
    EventSeverity,
    InstrumentationConfig,
    MetricDefinition,
    MetricKind,
    OperationDefinition,
    SpanRole,
    TelemetryRecord,
    TelemetryRecordKind,
    TelemetryValue,
    content_size,
)
from agentic_harness.shared.observability.instrumentation.policies import (
    AttributeEnricher,
    DefaultMetricDimensionPolicy,
    DefaultRedactor,
    MetricDimensionPolicy,
    Redactor,
    TelemetryRecorder,
)

_SPAN_KINDS = {
    SpanRole.INTERNAL: SpanKind.INTERNAL,
    SpanRole.SERVER: SpanKind.SERVER,
    SpanRole.CLIENT: SpanKind.CLIENT,
    SpanRole.PRODUCER: SpanKind.PRODUCER,
    SpanRole.CONSUMER: SpanKind.CONSUMER,
}
_LOG_LEVELS = {
    EventSeverity.DEBUG: logging.DEBUG,
    EventSeverity.INFO: logging.INFO,
    EventSeverity.WARNING: logging.WARNING,
    EventSeverity.ERROR: logging.ERROR,
}


class Instrumentation:
    """Policy-driven instrumentation for one OpenTelemetry scope.

    The class obtains only API-level tracer/meter objects. With no SDK/provider
    installed, OpenTelemetry supplies no-op implementations and application
    behavior remains unchanged.
    """

    def __init__(
        self,
        config: InstrumentationConfig,
        *,
        tracer: Tracer | None = None,
        meter: Meter | None = None,
        logger: logging.Logger | None = None,
        redactor: Redactor | None = None,
        enricher: AttributeEnricher | None = None,
        metric_dimension_policy: MetricDimensionPolicy | None = None,
        recorder: TelemetryRecorder | None = None,
    ) -> None:
        self.config = config
        self._tracer = tracer or trace.get_tracer(
            config.scope_name,
            config.scope_version,
            schema_url=config.schema_url,
        )
        self._meter = meter or metrics.get_meter(
            config.scope_name,
            config.scope_version,
            schema_url=config.schema_url,
        )
        self._logger = logger or logging.getLogger(config.scope_name)
        self._redactor = redactor or DefaultRedactor(config.attributes)
        self._enricher = enricher
        self._metric_dimensions = metric_dimension_policy or DefaultMetricDimensionPolicy(
            config.attributes
        )
        self._recorder = recorder
        self._counters: dict[tuple[str, str, str], Any] = {}
        self._histograms: dict[tuple[str, str, str], Any] = {}

    @contextmanager
    def span(
        self,
        operation: OperationDefinition | str,
        *,
        attributes: Mapping[str, Any] | None = None,
        content: Mapping[ContentKind | str, Any] | None = None,
    ) -> Iterator[Span]:
        """Start an operation span and preserve application exceptions."""

        definition = self._operation(operation)
        normalized = self._operation_attributes(definition, attributes, content)
        with self._otel_span(definition, normalized) as otel_span:
            try:
                yield otel_span
            except BaseException as exc:
                self._mark_error(otel_span, exc)
                self._record(
                    TelemetryRecord(
                        kind=TelemetryRecordKind.SPAN,
                        name=definition.name,
                        status="error",
                        attributes={**normalized, "error.type": type(exc).__name__},
                    )
                )
                raise
            else:
                self._record(
                    TelemetryRecord(
                        kind=TelemetryRecordKind.SPAN,
                        name=definition.name,
                        status="ok",
                        attributes=normalized,
                    )
                )

    def operation(
        self,
        operation: OperationDefinition | str,
        *,
        attributes: Mapping[str, Any] | None = None,
        content: Mapping[ContentKind | str, Any] | None = None,
    ) -> AbstractContextManager[Span]:
        """Alias for :meth:`span`, useful at agent/tool operation boundaries."""

        return self.span(operation, attributes=attributes, content=content)

    def event(
        self,
        event: EventDefinition | str,
        *,
        attributes: Mapping[str, Any] | None = None,
    ) -> None:
        """Emit one sanitized active-span event and trace-correlated log."""

        definition = event if isinstance(event, EventDefinition) else EventDefinition(name=event)
        combined = {**definition.attributes, **dict(attributes or {})}
        normalized = self._sanitize(combined, allow_high_cardinality=False)
        normalized.update(self._journey_attributes())
        normalized.update(self._identity_attributes())
        normalized.update(self._correlation_attributes())
        span = trace.get_current_span()
        try:
            span.add_event(definition.name, attributes=normalized)
        except Exception:
            self._handle_instrumentation_error()
        log_extra: dict[str, Any] = {
            "telemetry_event": definition.name,
            "telemetry_attributes": normalized,
            **trace_log_correlation(),
        }
        try:
            self._logger.log(_LOG_LEVELS[definition.severity], definition.name, extra=log_extra)
        except Exception:
            self._handle_instrumentation_error()
        self._record(
            TelemetryRecord(
                kind=TelemetryRecordKind.EVENT,
                name=definition.name,
                status=definition.severity.value,
                attributes={**normalized, **self._correlation_attributes()},
            )
        )

    def counter(
        self,
        metric: MetricDefinition | str,
        value: int | float = 1,
        *,
        attributes: Mapping[str, Any] | None = None,
    ) -> None:
        """Add to a monotonic counter using bounded, declared dimensions."""

        definition = self._metric(metric, MetricKind.COUNTER)
        if value < 0:
            raise ValueError("counter value must be non-negative")
        dimensions = self._metric_attributes(definition, attributes)
        key = (definition.name, definition.unit, definition.description)
        try:
            instrument = self._counters.get(key)
            if instrument is None:
                instrument = self._meter.create_counter(
                    definition.name,
                    unit=definition.unit,
                    description=definition.description,
                )
                self._counters[key] = instrument
            instrument.add(value, attributes=dimensions)
        except Exception:
            self._handle_instrumentation_error()
        self._record(
            TelemetryRecord(
                kind=TelemetryRecordKind.COUNTER,
                name=definition.name,
                value=value,
                attributes=dimensions,
            )
        )

    def histogram(
        self,
        metric: MetricDefinition | str,
        value: int | float,
        *,
        attributes: Mapping[str, Any] | None = None,
    ) -> None:
        """Record a histogram observation using bounded, declared dimensions."""

        definition = self._metric(metric, MetricKind.HISTOGRAM)
        dimensions = self._metric_attributes(definition, attributes)
        key = (definition.name, definition.unit, definition.description)
        try:
            instrument = self._histograms.get(key)
            if instrument is None:
                instrument = self._meter.create_histogram(
                    definition.name,
                    unit=definition.unit,
                    description=definition.description,
                )
                self._histograms[key] = instrument
            instrument.record(value, attributes=dimensions)
        except Exception:
            self._handle_instrumentation_error()
        self._record(
            TelemetryRecord(
                kind=TelemetryRecordKind.HISTOGRAM,
                name=definition.name,
                value=value,
                attributes=dimensions,
            )
        )

    @staticmethod
    def _operation(operation: OperationDefinition | str) -> OperationDefinition:
        return (
            operation
            if isinstance(operation, OperationDefinition)
            else OperationDefinition(name=operation)
        )

    @staticmethod
    def _metric(metric: MetricDefinition | str, kind: MetricKind) -> MetricDefinition:
        definition = (
            metric
            if isinstance(metric, MetricDefinition)
            else MetricDefinition(name=metric, kind=kind)
        )
        if definition.kind is not kind:
            raise ValueError(f"metric {definition.name!r} is {definition.kind}, expected {kind}")
        return definition

    def _operation_attributes(
        self,
        operation: OperationDefinition,
        attributes: Mapping[str, Any] | None,
        content: Mapping[ContentKind | str, Any] | None,
    ) -> dict[str, TelemetryValue]:
        combined: dict[str, Any] = {
            **self.config.static_attributes,
            **operation.semantic_attributes(),
            **dict(attributes or {}),
        }
        if self._enricher is not None:
            try:
                combined.update(self._enricher(operation, combined))
            except Exception:
                self._handle_instrumentation_error()
        normalized = self._sanitize(combined, allow_high_cardinality=False)
        content_attributes = self._content_attributes(content)
        correlation_attributes = self._correlation_attributes()
        journey_attributes = self._journey_attributes()
        identity_attributes = self._identity_attributes()
        normalized.update(content_attributes)
        normalized.update(correlation_attributes)
        normalized.update(journey_attributes)
        normalized.update(identity_attributes)

        # Correlation and content-policy evidence must not disappear merely
        # because a caller supplied many optional attributes. Reserve space for
        # those keys, then fill the remaining budget deterministically.
        priority_keys = (
            tuple(correlation_attributes)
            + tuple(journey_attributes)
            + tuple(identity_attributes)
            + tuple(content_attributes)
            + ("agentic.operation.name", "agentic.operation.kind")
        )
        ordered: dict[str, TelemetryValue] = {}
        for key in priority_keys:
            if key in normalized and key not in ordered:
                ordered[key] = normalized[key]
        for key, value in normalized.items():
            if len(ordered) >= self.config.attributes.max_attributes:
                break
            ordered.setdefault(key, value)
        return dict(list(ordered.items())[: self.config.attributes.max_attributes])

    def _content_attributes(
        self,
        content: Mapping[ContentKind | str, Any] | None,
    ) -> dict[str, TelemetryValue]:
        captured: dict[str, TelemetryValue] = {}
        for raw_kind, value in (content or {}).items():
            kind = ContentKind(raw_kind)
            mode = self.config.content.mode_for(kind)
            if mode is ContentCaptureMode.NONE:
                continue
            prefix = f"agentic.content.{kind.value}"
            captured[f"{prefix}.type"] = type(value).__name__[:64]
            size = content_size(value)
            if size is not None:
                captured[f"{prefix}.size"] = size
            if mode is ContentCaptureMode.REDACTED:
                try:
                    redacted = self._redactor(prefix, value)
                except Exception:
                    self._handle_instrumentation_error()
                    redacted = None
                if redacted is not None:
                    if isinstance(redacted, str):
                        redacted = redacted[: self.config.content.max_redacted_length]
                    captured[f"{prefix}.redacted"] = redacted
        return captured

    def _metric_attributes(
        self,
        metric: MetricDefinition,
        attributes: Mapping[str, Any] | None,
    ) -> dict[str, TelemetryValue]:
        try:
            selected = self._metric_dimensions(metric, attributes or {})
        except Exception:
            self._handle_instrumentation_error()
            selected = {}
        selected = {
            key: value for key, value in selected.items() if key in metric.allowed_dimensions
        }
        return self._sanitize(
            selected,
            allow_high_cardinality=False,
            limit=metric.max_dimensions,
        )

    def _sanitize(
        self,
        attributes: Mapping[str, Any],
        *,
        allow_high_cardinality: bool,
        limit: int | None = None,
    ) -> dict[str, TelemetryValue]:
        policy = self.config.attributes
        normalized: dict[str, TelemetryValue] = {}
        maximum = policy.max_attributes if limit is None else min(limit, policy.max_attributes)
        for raw_key in sorted(attributes):
            if len(normalized) >= maximum:
                break
            key = str(raw_key)[: policy.max_key_length]
            lowered = key.lower()
            if not allow_high_cardinality and any(
                fragment in lowered for fragment in policy.high_cardinality_key_fragments
            ):
                continue
            try:
                value = self._redactor(key, attributes[raw_key])
            except Exception:
                self._handle_instrumentation_error()
                continue
            if value is not None:
                normalized[key] = value
        return normalized

    def _correlation_attributes(self) -> dict[str, TelemetryValue]:
        correlation = current_correlation()
        return correlation.as_attributes() if correlation is not None else {}

    @staticmethod
    def _journey_attributes() -> dict[str, TelemetryValue]:
        journey = current_journey()
        return journey.as_span_attributes() if journey is not None else {}

    @staticmethod
    def _identity_attributes() -> dict[str, TelemetryValue]:
        evidence = current_identity_evidence()
        return evidence.as_span_attributes() if evidence is not None else {}

    @contextmanager
    def _otel_span(
        self,
        operation: OperationDefinition,
        attributes: Mapping[str, TelemetryValue],
    ) -> Iterator[Span]:
        manager = None
        span: Span = trace.INVALID_SPAN
        try:
            manager = self._tracer.start_as_current_span(
                operation.name,
                kind=_SPAN_KINDS[operation.span_role],
                attributes=dict(attributes),
                record_exception=False,
                set_status_on_exception=False,
            )
            span = manager.__enter__()
        except Exception:
            self._handle_instrumentation_error()
            manager = None
        try:
            yield span
        finally:
            if manager is not None:
                try:
                    manager.__exit__(*sys.exc_info())
                except Exception:
                    self._handle_instrumentation_error()

    def _mark_error(self, span: Span, exc: BaseException) -> None:
        try:
            span.record_exception(exc)
            span.set_status(Status(StatusCode.ERROR, str(exc)[:256]))
        except Exception:
            self._handle_instrumentation_error()

    def _record(self, record: TelemetryRecord) -> None:
        if self._recorder is None:
            return
        try:
            self._recorder.record(record)
        except Exception:
            self._handle_instrumentation_error()

    def _handle_instrumentation_error(self) -> None:
        if not self.config.fail_open:
            raise


def instrumentation(
    scope_name: str,
    scope_version: str | None = None,
    *,
    config: InstrumentationConfig | None = None,
    **kwargs: Any,
) -> Instrumentation:
    """Create instrumentation without configuring providers or exporters."""

    resolved = config or InstrumentationConfig(
        scope_name=scope_name,
        scope_version=scope_version,
    )
    return Instrumentation(resolved, **kwargs)
