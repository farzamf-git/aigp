"""Focused tests for safe exporter-neutral instrumentation."""

from __future__ import annotations

import logging

import pytest
from opentelemetry import baggage
from pydantic import ValidationError

from agentic_harness.shared.observability import (
    ContentCaptureMode,
    ContentCapturePolicy,
    ContentKind,
    CorrelationContext,
    InMemoryTelemetryRecorder,
    Instrumentation,
    InstrumentationConfig,
    MetricDefinition,
    MetricKind,
    OperationDefinition,
    OperationKind,
    TelemetryRecordKind,
    correlation_scope,
    current_correlation,
    instrumentation,
    trace_log_correlation,
)


def test_no_sdk_is_noop_safe_and_records_normalized_span() -> None:
    recorder = InMemoryTelemetryRecorder()
    obs = instrumentation("tests.noop", recorder=recorder)

    with obs.operation("run_agent", attributes={"status": "ok", "password": "bad"}):
        pass

    record = recorder.by_kind(TelemetryRecordKind.SPAN)[0]
    assert record.name == "run_agent"
    assert record.status == "ok"
    assert record.attributes["status"] == "ok"
    assert "password" not in record.attributes


def test_content_is_denied_by_default() -> None:
    recorder = InMemoryTelemetryRecorder()
    obs = instrumentation("tests.content", recorder=recorder)

    with obs.span(
        "invoke_model",
        content={
            ContentKind.PROMPT: "private prompt",
            ContentKind.TOOL_ARGUMENTS: {"ssn": "000-00-0000"},
            ContentKind.TOOL_RESULT: "private result",
        },
    ):
        pass

    attributes = recorder.by_kind("span")[0].attributes
    assert all("content" not in key for key in attributes)
    assert "private prompt" not in repr(attributes)
    assert "000-00-0000" not in repr(attributes)


def test_metadata_capture_records_only_type_and_size() -> None:
    recorder = InMemoryTelemetryRecorder()
    config = InstrumentationConfig(
        scope_name="tests.metadata",
        content=ContentCapturePolicy(prompt=ContentCaptureMode.METADATA),
    )
    obs = Instrumentation(config, recorder=recorder)

    with obs.span("invoke_model", content={ContentKind.PROMPT: "do not expose"}):
        pass

    attributes = recorder.by_kind("span")[0].attributes
    assert attributes["agentic.content.prompt.type"] == "str"
    assert attributes["agentic.content.prompt.size"] == 13
    assert "do not expose" not in repr(attributes)


def test_redacted_capture_requires_and_bounds_redactor_output() -> None:
    recorder = InMemoryTelemetryRecorder()
    config = InstrumentationConfig(
        scope_name="tests.redacted",
        content=ContentCapturePolicy(
            tool_result=ContentCaptureMode.REDACTED,
            max_redacted_length=8,
        ),
    )
    obs = Instrumentation(
        config,
        recorder=recorder,
        redactor=lambda _key, _value: "reviewed-redaction",
    )

    with obs.span("tool", content={ContentKind.TOOL_RESULT: "secret"}):
        pass

    attributes = recorder.by_kind("span")[0].attributes
    assert attributes["agentic.content.tool_result.redacted"] == "reviewed"
    assert "secret" not in repr(attributes)


def test_default_redacted_capture_never_preserves_raw_content() -> None:
    recorder = InMemoryTelemetryRecorder()
    config = InstrumentationConfig(
        scope_name="tests.default-redaction",
        content=ContentCapturePolicy(model_output=ContentCaptureMode.REDACTED),
    )
    obs = Instrumentation(config, recorder=recorder)

    with obs.span("model", content={ContentKind.MODEL_OUTPUT: "private output"}):
        pass

    attributes = recorder.by_kind("span")[0].attributes
    assert attributes["agentic.content.model_output.redacted"] == "[REDACTED]"
    assert "private output" not in repr(attributes)


def test_metric_dimensions_are_allowlisted_bounded_and_low_cardinality() -> None:
    recorder = InMemoryTelemetryRecorder()
    obs = instrumentation("tests.metrics", recorder=recorder)
    counter = MetricDefinition(
        name="agent.invocations",
        kind=MetricKind.COUNTER,
        allowed_dimensions=frozenset({"operation", "status", "session_id", "authorization"}),
        max_dimensions=2,
    )

    obs.counter(
        counter,
        attributes={
            "operation": "extract",
            "status": "ok",
            "session_id": "high-cardinality",
            "authorization": "secret",
            "undeclared": "ignored",
        },
    )

    attributes = recorder.by_kind("counter")[0].attributes
    assert attributes == {"operation": "extract", "status": "ok"}


def test_histogram_definition_kind_is_enforced() -> None:
    obs = instrumentation("tests.metric-kind")
    wrong = MetricDefinition(name="duration", kind=MetricKind.COUNTER)

    with pytest.raises(ValueError, match="expected histogram"):
        obs.histogram(wrong, 1.0)


def test_counter_rejects_negative_values() -> None:
    obs = instrumentation("tests.counter")

    with pytest.raises(ValueError, match="non-negative"):
        obs.counter("agent.calls", -1)


def test_custom_metric_policy_cannot_bypass_declared_dimensions() -> None:
    recorder = InMemoryTelemetryRecorder()
    obs = instrumentation(
        "tests.dimension-policy",
        recorder=recorder,
        metric_dimension_policy=lambda _metric, _attributes: {
            "operation": "run",
            "unexpected": "must-drop",
        },
    )
    metric = MetricDefinition(
        name="agent.calls",
        kind=MetricKind.COUNTER,
        allowed_dimensions=frozenset({"operation"}),
    )

    obs.counter(metric)

    assert recorder.by_kind("counter")[0].attributes == {"operation": "run"}


def test_correlation_scope_uses_baggage_and_restores_nested_context() -> None:
    outer = CorrelationContext(correlation_id="corr-1", run_id="run-1")
    inner = CorrelationContext(correlation_id="corr-2")

    assert current_correlation() is None
    with correlation_scope(outer):
        assert current_correlation() == outer
        assert baggage.get_baggage("agentic.correlation_id") == "corr-1"
        with correlation_scope(inner):
            assert current_correlation() == inner
            assert baggage.get_baggage("agentic.correlation_id") == "corr-2"
        assert current_correlation() == outer
        assert baggage.get_baggage("agentic.correlation_id") == "corr-1"
    assert current_correlation() is None
    assert baggage.get_baggage("agentic.correlation_id") is None


def test_correlation_is_on_spans_but_never_implicit_metric_dimensions() -> None:
    recorder = InMemoryTelemetryRecorder()
    obs = instrumentation("tests.correlation", recorder=recorder)
    metric = MetricDefinition(
        name="agent.latency",
        kind=MetricKind.HISTOGRAM,
        allowed_dimensions=frozenset({"operation", "correlation_id"}),
    )

    with correlation_scope(CorrelationContext(correlation_id="corr-1", session_id="session-1")):
        with obs.span("run"):
            pass
        obs.histogram(
            metric,
            10,
            attributes={"operation": "run", "correlation_id": "corr-1"},
        )

    span_attributes = recorder.by_kind("span")[0].attributes
    metric_attributes = recorder.by_kind("histogram")[0].attributes
    assert span_attributes["agentic.correlation.id"] == "corr-1"
    assert span_attributes["agentic.session.id"] == "session-1"
    assert metric_attributes == {"operation": "run"}


def test_correlation_survives_optional_attribute_pressure() -> None:
    recorder = InMemoryTelemetryRecorder()
    config = InstrumentationConfig(
        scope_name="tests.correlation-priority",
        attributes={"max_attributes": 4},
    )
    obs = Instrumentation(config, recorder=recorder)

    with correlation_scope(CorrelationContext(correlation_id="corr-1", run_id="run-1")):
        with obs.span("run", attributes={f"optional.{index}": index for index in range(20)}):
            pass

    attributes = recorder.by_kind("span")[0].attributes
    assert attributes["agentic.correlation.id"] == "corr-1"
    assert attributes["agentic.run.id"] == "run-1"


def test_application_exception_is_recorded_and_re_raised() -> None:
    recorder = InMemoryTelemetryRecorder()
    obs = instrumentation("tests.errors", recorder=recorder)

    with pytest.raises(RuntimeError, match="business failure"):
        with obs.span("fail"):
            raise RuntimeError("business failure")

    record = recorder.by_kind("span")[0]
    assert record.status == "error"
    assert record.attributes["error.type"] == "RuntimeError"


def test_event_emits_sanitized_correlated_log(caplog: pytest.LogCaptureFixture) -> None:
    recorder = InMemoryTelemetryRecorder()
    logger = logging.getLogger("tests.events")
    obs = instrumentation("tests.events", recorder=recorder, logger=logger)

    with caplog.at_level(logging.INFO, logger="tests.events"):
        with correlation_scope(CorrelationContext(run_id="run-1")):
            obs.event("tool.completed", attributes={"status": "ok", "api_key": "secret"})

    record = recorder.by_kind("event")[0]
    assert record.attributes["status"] == "ok"
    assert record.attributes["agentic.run.id"] == "run-1"
    assert "api_key" not in record.attributes
    assert caplog.records[0].telemetry_event == "tool.completed"
    assert caplog.records[0].agentic_run_id == "run-1"


def test_trace_log_correlation_is_empty_without_active_span_or_scope() -> None:
    assert trace_log_correlation() == {}


def test_models_are_strict_and_immutable() -> None:
    operation = OperationDefinition(name="invoke", kind=OperationKind.AGENT)
    with pytest.raises(ValidationError):
        operation.name = "changed"  # type: ignore[misc]
    with pytest.raises(ValidationError):
        OperationDefinition(name="bad operation name")
