"""Focused tests for immutable CI evidence and the release-candidate gate."""

import pytest
from pydantic import ValidationError

from agentic_harness.governance.evaluation import (
    EvaluationRunner,
    InMemoryDataset,
    InMemoryTrajectories,
    RegressionBudget,
    StructuredMatchEvaluator,
    run_suite,
)
from agentic_harness.governance.evaluation.models import (
    DatasetManifest,
    EvaluationCase,
    TrajectoryEvidence,
)
from agentic_harness_delivery.ci import (
    ArtifactEvidence,
    CheckEvidence,
    CheckStatus,
    CICheck,
    ReleaseCandidateBlocked,
    ReleaseGatePolicy,
    evaluation_evidence_from_suite,
    produce_release_candidate,
)

_DIGEST = "a" * 64


def _suite(*, passing: bool = True):
    expected = {"decision": "approve"}
    output = expected if passing else {"decision": "decline"}
    case = EvaluationCase(case_id="case-1", input={}, expected=expected)
    dataset = InMemoryDataset(
        DatasetManifest(name="release", version="v1", case_ids=(case.case_id,)),
        (case,),
    )
    trajectories = InMemoryTrajectories((TrajectoryEvidence(case_id=case.case_id, output=output),))
    run = EvaluationRunner((StructuredMatchEvaluator(),)).run(
        dataset,
        trajectories,
        budget=RegressionBudget(),
        enforce_budget=False,
    )
    return run_suite([run], suite="release", enforce=False)


def _artifact(artifact_id: str = "image"):
    return ArtifactEvidence(
        artifact_id=artifact_id,
        kind="container-image",
        digest=_DIGEST,
        location="registry.example/repository@sha256:" + _DIGEST,
    )


def _policy(*checks: CICheck):
    return ReleaseGatePolicy(policy_id="release-policy@v1", checks=checks)


def test_passing_evaluation_and_required_checks_produce_immutable_candidate():
    evaluation = evaluation_evidence_from_suite(
        _suite(),
        artifacts=(_artifact("evaluation-report"),),
    )
    check = CheckEvidence(
        check_id="unit-tests",
        status=CheckStatus.PASSED,
        summary="All focused tests passed",
    )

    candidate = produce_release_candidate(
        candidate_id="candidate-1",
        source_revision="abc123",
        policy=_policy(CICheck(check_id="unit-tests", description="Run unit tests")),
        artifacts=(_artifact(),),
        checks=(check,),
        evaluation=evaluation,
    )

    assert candidate.evaluation.passed
    assert candidate.checks == (check,)
    assert candidate.policy_id == "release-policy@v1"
    with pytest.raises(ValidationError):
        candidate.source_revision = "changed"


def test_release_candidate_requires_evaluation_evidence():
    with pytest.raises(ReleaseCandidateBlocked) as exc:
        produce_release_candidate(
            candidate_id="candidate-1",
            source_revision="abc123",
            policy=_policy(),
            artifacts=(_artifact(),),
            checks=(),
            evaluation=None,
        )

    assert exc.value.reasons == ("passing evaluation evidence is required",)


def test_failed_evaluation_blocks_release_even_without_other_required_checks():
    evaluation = evaluation_evidence_from_suite(_suite(passing=False))

    with pytest.raises(ReleaseCandidateBlocked) as exc:
        produce_release_candidate(
            candidate_id="candidate-1",
            source_revision="abc123",
            policy=_policy(),
            artifacts=(_artifact(),),
            checks=(),
            evaluation=evaluation,
        )

    assert "evaluation suite 'release' did not pass" in exc.value.reasons


@pytest.mark.parametrize("status", [CheckStatus.FAILED, CheckStatus.ERROR, CheckStatus.SKIPPED])
def test_nonpassing_required_check_blocks_release(status):
    evidence = CheckEvidence(
        check_id="contracts",
        status=status,
        summary="Contract check did not pass",
    )

    with pytest.raises(ReleaseCandidateBlocked) as exc:
        produce_release_candidate(
            candidate_id="candidate-1",
            source_revision="abc123",
            policy=_policy(CICheck(check_id="contracts", description="Validate contracts")),
            artifacts=(_artifact(),),
            checks=(evidence,),
            evaluation=evaluation_evidence_from_suite(_suite()),
        )

    assert any("required check 'contracts' did not pass" in reason for reason in exc.value.reasons)


def test_missing_required_check_blocks_but_optional_failure_is_preserved():
    policy = _policy(
        CICheck(check_id="required", description="Required check"),
        CICheck(check_id="advisory", description="Advisory check", required=False),
    )
    advisory = CheckEvidence(
        check_id="advisory",
        status=CheckStatus.FAILED,
        summary="Advisory result",
    )

    with pytest.raises(ReleaseCandidateBlocked) as exc:
        produce_release_candidate(
            candidate_id="candidate-1",
            source_revision="abc123",
            policy=policy,
            artifacts=(_artifact(),),
            checks=(advisory,),
            evaluation=evaluation_evidence_from_suite(_suite()),
        )
    assert "required check 'required' has no evidence" in exc.value.reasons

    optional_only = produce_release_candidate(
        candidate_id="candidate-2",
        source_revision="abc124",
        policy=_policy(CICheck(check_id="advisory", description="Advisory", required=False)),
        artifacts=(_artifact(),),
        checks=(advisory,),
        evaluation=evaluation_evidence_from_suite(_suite()),
    )
    assert optional_only.checks == (advisory,)


def test_release_candidate_requires_content_addressed_artifact():
    with pytest.raises(ReleaseCandidateBlocked) as exc:
        produce_release_candidate(
            candidate_id="candidate-1",
            source_revision="abc123",
            policy=_policy(),
            artifacts=(),
            checks=(),
            evaluation=evaluation_evidence_from_suite(_suite()),
        )

    assert exc.value.reasons == ("at least one content-addressed release artifact is required",)


def test_empty_evaluation_suite_cannot_be_claimed_as_evidence():
    empty = run_suite([], suite="empty", enforce=False)

    with pytest.raises(ValidationError):
        evaluation_evidence_from_suite(empty)


def test_duplicate_check_evidence_is_rejected_by_gate():
    evidence = CheckEvidence(
        check_id="unit-tests",
        status=CheckStatus.PASSED,
        summary="Passed",
    )

    with pytest.raises(ReleaseCandidateBlocked) as exc:
        produce_release_candidate(
            candidate_id="candidate-1",
            source_revision="abc123",
            policy=_policy(),
            artifacts=(_artifact(),),
            checks=(evidence, evidence),
            evaluation=evaluation_evidence_from_suite(_suite()),
        )

    assert "duplicate check evidence for 'unit-tests'" in exc.value.reasons
