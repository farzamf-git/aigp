"""Tests for exact CI certification-suite release bindings."""

from __future__ import annotations

import pytest
from pydantic import ValidationError

from agentic_harness_delivery.ci import (
    ArtifactEvidence,
    CertificationSuitePolicy,
    CheckStatus,
    EvaluationEvidence,
    ReleaseCandidateBlocked,
    ReleaseGatePolicy,
    certify_suite,
    evaluation_evidence_digest,
    produce_release_candidate,
)

_HARNESS_PLAN = "a" * 64
_ADOPTION = "b" * 64
_SOURCE = "c" * 64
_ARTIFACT = "d" * 64


def _evaluation(*, status: CheckStatus = CheckStatus.PASSED) -> EvaluationEvidence:
    passed = status is CheckStatus.PASSED
    return EvaluationEvidence(
        suite="release",
        status=status,
        total_runs=1,
        passed_runs=int(passed),
        total_evaluations=1,
        passed_evaluations=int(passed),
        mean_score=1.0 if passed else 0.0,
        failed_run_ids=() if passed else ("run-1",),
    )


def _policy(evaluation: EvaluationEvidence) -> CertificationSuitePolicy:
    return CertificationSuitePolicy(
        harness_plan_digest=_HARNESS_PLAN,
        workload_adoption_digest=_ADOPTION,
        source_fingerprint=_SOURCE,
        evaluation_evidence_digest=evaluation_evidence_digest(evaluation),
    )


def _artifact() -> ArtifactEvidence:
    return ArtifactEvidence(
        artifact_id="application",
        kind="container-image",
        digest=_ARTIFACT,
    )


def test_certification_suite_binds_exact_normalized_inputs() -> None:
    evaluation = _evaluation()
    policy = _policy(evaluation)

    evidence = certify_suite(
        policy=policy,
        harness_plan_digest=_HARNESS_PLAN,
        workload_adoption_digest=_ADOPTION,
        source_fingerprint=_SOURCE,
        evaluation=evaluation,
    )

    assert evidence.policy_id == policy.policy_id
    assert evidence.evaluation_evidence_digest == evaluation_evidence_digest(evaluation)
    evidence.require_policy(policy)


def test_certification_suite_requires_sha256_values() -> None:
    evaluation = _evaluation()

    with pytest.raises(ValidationError, match="harness_plan_digest"):
        CertificationSuitePolicy(
            harness_plan_digest="a" * 32,
            workload_adoption_digest=_ADOPTION,
            source_fingerprint=_SOURCE,
            evaluation_evidence_digest=evaluation_evidence_digest(evaluation),
        )


@pytest.mark.parametrize(
    ("field_name", "replacement"),
    [
        ("harness_plan_digest", "e" * 64),
        ("workload_adoption_digest", "e" * 64),
        ("source_fingerprint", "e" * 64),
    ],
)
def test_certification_suite_rejects_any_digest_drift(
    field_name: str,
    replacement: str,
) -> None:
    evaluation = _evaluation()
    policy = _policy(evaluation)
    actual = {
        "harness_plan_digest": _HARNESS_PLAN,
        "workload_adoption_digest": _ADOPTION,
        "source_fingerprint": _SOURCE,
    }
    actual[field_name] = replacement

    with pytest.raises(ValueError, match=field_name.replace("_", " ")):
        certify_suite(policy=policy, evaluation=evaluation, **actual)


def test_certification_suite_rejects_failed_or_changed_evaluation() -> None:
    passing = _evaluation()
    policy = _policy(passing)

    with pytest.raises(ValueError, match="passing evaluation"):
        certify_suite(
            policy=policy,
            harness_plan_digest=_HARNESS_PLAN,
            workload_adoption_digest=_ADOPTION,
            source_fingerprint=_SOURCE,
            evaluation=_evaluation(status=CheckStatus.FAILED),
        )

    changed = passing.model_copy(update={"mean_score": 0.9})
    with pytest.raises(ValueError, match="evaluation evidence digest"):
        certify_suite(
            policy=policy,
            harness_plan_digest=_HARNESS_PLAN,
            workload_adoption_digest=_ADOPTION,
            source_fingerprint=_SOURCE,
            evaluation=changed,
        )


def test_release_candidate_embeds_suite_policy_and_evidence_for_signing() -> None:
    evaluation = _evaluation()
    suite_policy = _policy(evaluation)
    suite_evidence = certify_suite(
        policy=suite_policy,
        harness_plan_digest=_HARNESS_PLAN,
        workload_adoption_digest=_ADOPTION,
        source_fingerprint=_SOURCE,
        evaluation=evaluation,
    )

    candidate = produce_release_candidate(
        candidate_id="candidate-1",
        source_revision="revision-1",
        policy=ReleaseGatePolicy(
            policy_id="release@v1",
            certification_suite=suite_policy,
        ),
        artifacts=(_artifact(),),
        checks=(),
        evaluation=evaluation,
        certification_suite=suite_evidence,
    )

    assert candidate.certification_suite == suite_evidence
    serialized = candidate.model_dump(mode="json")
    assert serialized["policy"]["certification_suite"] == suite_policy.model_dump(mode="json")
    assert serialized["certification_suite"] == suite_evidence.model_dump(mode="json")


def test_release_candidate_fails_closed_without_exact_suite_evidence() -> None:
    evaluation = _evaluation()
    policy = ReleaseGatePolicy(
        policy_id="release@v1",
        certification_suite=_policy(evaluation),
    )

    with pytest.raises(ReleaseCandidateBlocked, match="certification-suite evidence is required"):
        produce_release_candidate(
            candidate_id="candidate-1",
            source_revision="revision-1",
            policy=policy,
            artifacts=(_artifact(),),
            checks=(),
            evaluation=evaluation,
        )

    evidence = certify_suite(
        policy=policy.certification_suite,
        harness_plan_digest=_HARNESS_PLAN,
        workload_adoption_digest=_ADOPTION,
        source_fingerprint=_SOURCE,
        evaluation=evaluation,
    )
    changed = evaluation.model_copy(update={"mean_score": 0.9})
    with pytest.raises(ReleaseCandidateBlocked, match="does not bind candidate evaluation"):
        produce_release_candidate(
            candidate_id="candidate-2",
            source_revision="revision-2",
            policy=policy,
            artifacts=(_artifact(),),
            checks=(),
            evaluation=changed,
            certification_suite=evidence,
        )
