"""Deterministic telemetry accuracy evaluation tests."""

from agentic_harness.shared.observability import (
    TelemetryAccuracyProfile,
    TelemetrySpanObservation,
    evaluate_telemetry_accuracy,
)

_IDENTITY = {
    "principal_ref": "principal-ref",
    "tenant_ref": "tenant-ref",
    "job_ref": "job-ref",
    "authority_ref": "authority-ref",
    "authority_version": 1,
    "agent_ref": "agent-ref",
    "workload_ref": "workload-ref",
    "runtime_ref": "runtime-ref",
}


def _span(
    *,
    component: str = "supervisor",
    name: str = "pipeline",
    span_id: str = "1" * 16,
    identity: dict[str, str | int] | None = None,
) -> TelemetrySpanObservation:
    return TelemetrySpanObservation(
        component=component,
        source="aws/spans",
        name=name,
        trace_id="a" * 32,
        span_id=span_id,
        start_time_unix_nano=100,
        end_time_unix_nano=200,
        duration_nano=100,
        journey_id="jrn_test",
        application_owned=True,
        identity=identity or _IDENTITY,
    )


def _profile() -> TelemetryAccuracyProfile:
    return TelemetryAccuracyProfile(
        journey_id="jrn_test",
        required_components=frozenset({"supervisor", "quality"}),
        required_span_prefixes=frozenset({"pipeline", "agent"}),
        identity_required_components=frozenset({"supervisor", "quality"}),
        expected_identity={
            "principal_ref": "principal-ref",
            "authority_version": 1,
        },
        maximum_duration_error_nano=0,
        require_shared_trace=True,
    )


def test_accuracy_accepts_complete_identity_correlated_trace() -> None:
    evaluation = evaluate_telemetry_accuracy(
        [
            _span(),
            _span(
                component="quality",
                name="agent.quality",
                span_id="2" * 16,
                identity={**_IDENTITY, "agent_ref": "quality-ref"},
            ),
        ],
        _profile(),
    )

    assert evaluation.complete is True
    assert evaluation.gaps == ()
    assert evaluation.observed_components == frozenset({"supervisor", "quality"})


def test_accuracy_reports_timing_topology_and_identity_failures() -> None:
    bad = _span(
        component="quality",
        name="agent.quality",
        identity={
            **_IDENTITY,
            "principal_ref": "different-principal",
            "agent_ref": "quality-ref",
        },
    ).model_copy(
        update={
            "end_time_unix_nano": 300,
            "duration_nano": 1,
            "status_code": "ERROR",
            "journey_id": "jrn_wrong",
        }
    )

    evaluation = evaluate_telemetry_accuracy([bad, bad], _profile())

    assert evaluation.complete is False
    assert "component_missing:supervisor" in evaluation.gaps
    assert "span_prefix_missing:pipeline" in evaluation.gaps
    assert any(gap.startswith("duplicate_span_id:") for gap in evaluation.gaps)
    assert "duration_mismatch:quality:agent.quality" in evaluation.gaps
    assert "error_span:quality:agent.quality" in evaluation.gaps
    assert "journey_mismatch:quality:agent.quality" in evaluation.gaps
    assert "identity_expected_value_mismatch:principal_ref" in evaluation.gaps


def test_accuracy_rejects_component_identity_drift() -> None:
    first = _span()
    second = _span(
        name="pipeline.phase",
        span_id="2" * 16,
        identity={**_IDENTITY, "workload_ref": "different-workload"},
    )

    evaluation = evaluate_telemetry_accuracy(
        [first, second],
        TelemetryAccuracyProfile(
            journey_id="jrn_test",
            required_components=frozenset({"supervisor"}),
            identity_required_components=frozenset({"supervisor"}),
            require_shared_trace=False,
        ),
    )

    assert "component_identity_inconsistent:supervisor:workload_ref" in evaluation.gaps
