"""Context-compilation certification is reusable and content-free."""

from agentic_harness_testing.evidence import (
    ContextCompilationEvidenceProfile,
    evaluate_context_compilation_evidence,
)

_REFERENCES = frozenset({"principal_ref", "job_ref"})
_EVIDENCE = frozenset(
    {
        "journey_ref",
        "destination",
        "plan_id",
        "plan_version",
        "profile",
        "outcome",
        "tactic_count",
    }
)


def _profile() -> ContextCompilationEvidenceProfile:
    return ContextCompilationEvidenceProfile(
        journey_id="journey-1",
        required_destinations=frozenset({"worker", "quality"}),
        expected_plan_ids={"worker": "app-worker", "quality": "app-quality"},
        required_reference_fields=_REFERENCES,
        allowed_evidence_fields=_EVIDENCE,
        journey_field="journey_ref",
    )


def _event(destination: str) -> dict[str, object]:
    return {
        "source": f"/runtime/{destination}",
        "attributes": {
            "journey_ref": "journey-1",
            "destination": destination,
            "plan_id": f"app-{destination}",
            "plan_version": "v1",
            "profile": "secure",
            "outcome": "succeeded",
            "tactic_count": 2,
            "principal_ref": "ref_principal",
            "job_ref": "ref_job",
        },
    }


def test_complete_evidence_passes() -> None:
    evaluation = evaluate_context_compilation_evidence(
        (_event("worker"), _event("quality")),
        _profile(),
    )

    assert evaluation.complete
    assert evaluation.as_dict()["event_count"] == 2


def test_unsafe_content_and_missing_destination_fail() -> None:
    unsafe = _event("worker")
    unsafe["attributes"]["document_text"] = "private content"  # type: ignore[index]

    evaluation = evaluate_context_compilation_evidence((unsafe,), _profile())

    assert not evaluation.complete
    assert "context_unapproved_telemetry_fields:worker" in evaluation.gaps
    assert "context_destination_missing:quality" in evaluation.gaps
