from agentic_harness.shared.observability import (
    IdentityEvidence,
    InMemoryTelemetryRecorder,
    MetricDefinition,
    MetricKind,
    identity_evidence_scope,
    instrumentation,
)


def test_identity_evidence_joins_spans_events_but_not_metrics():
    recorder = InMemoryTelemetryRecorder()
    obs = instrumentation("test.identity", recorder=recorder)
    metric = MetricDefinition(
        name="agent.calls",
        kind=MetricKind.COUNTER,
        allowed_dimensions=frozenset({"agentic.authority.ref"}),
    )
    evidence = IdentityEvidence(
        authority_ref="authority-1",
        authority_version=2,
        workload_ref="workload-1",
    )
    with identity_evidence_scope(evidence):
        with obs.span("run"):
            obs.event("authorized")
        obs.counter(metric, attributes={"agentic.authority.ref": "authority-1"})
    assert recorder.by_kind("span")[0].attributes["agentic.authority.ref"] == "authority-1"
    assert recorder.by_kind("event")[0].attributes["agentic.workload.ref"] == "workload-1"
    assert recorder.by_kind("counter")[0].attributes == {}
