"""Build immutable release candidates from verified CI evidence."""

from __future__ import annotations

from collections.abc import Iterable

from agentic_harness.governance.evaluation import SuiteResult
from agentic_harness_delivery.ci.contracts.certification import (
    CertificationSuiteEvidence,
    evaluation_evidence_digest,
)
from agentic_harness_delivery.ci.contracts.evidence import (
    ArtifactEvidence,
    CheckEvidence,
    CheckStatus,
    EvaluationEvidence,
    EvidenceAttribute,
)
from agentic_harness_delivery.ci.contracts.releases import ReleaseCandidate, ReleaseGatePolicy


class ReleaseCandidateBlocked(RuntimeError):
    """Raised when CI evidence does not satisfy the release gate."""

    def __init__(self, reasons: Iterable[str]) -> None:
        self.reasons = tuple(reasons)
        super().__init__("release candidate blocked: " + "; ".join(self.reasons))


def evaluation_evidence_from_suite(
    result: SuiteResult,
    *,
    artifacts: Iterable[ArtifactEvidence] = (),
    attributes: Iterable[EvidenceAttribute] = (),
) -> EvaluationEvidence:
    """Normalize a completed evaluation suite into immutable CI evidence."""

    return EvaluationEvidence(
        suite=result.suite,
        status=CheckStatus.PASSED if result.passed else CheckStatus.FAILED,
        total_runs=result.summary.total_runs,
        passed_runs=result.summary.passed_runs,
        total_evaluations=result.summary.total_evaluations,
        passed_evaluations=result.summary.passed_evaluations,
        mean_score=result.summary.mean_score,
        failed_run_ids=result.failed_run_ids,
        artifacts=tuple(artifacts),
        attributes=tuple(attributes),
    )


def produce_release_candidate(
    *,
    candidate_id: str,
    source_revision: str,
    policy: ReleaseGatePolicy,
    artifacts: Iterable[ArtifactEvidence],
    checks: Iterable[CheckEvidence],
    evaluation: EvaluationEvidence | None,
    certification_suite: CertificationSuiteEvidence | None = None,
    attributes: Iterable[EvidenceAttribute] = (),
) -> ReleaseCandidate:
    """Emit a candidate only when evaluation and every required check pass."""

    check_evidence = tuple(checks)
    release_artifacts = tuple(artifacts)
    reasons: list[str] = []

    if evaluation is None:
        reasons.append("passing evaluation evidence is required")
    elif not evaluation.passed:
        reasons.append(f"evaluation suite {evaluation.suite!r} did not pass")

    expected_suite = policy.certification_suite
    if expected_suite is None and certification_suite is not None:
        reasons.append("certification-suite evidence requires release policy")
    elif expected_suite is not None:
        if certification_suite is None:
            reasons.append("certification-suite evidence is required")
        else:
            try:
                certification_suite.require_policy(expected_suite)
            except ValueError as exc:
                reasons.append(str(exc))
            if (
                evaluation is not None
                and certification_suite.evaluation_evidence_digest
                != evaluation_evidence_digest(evaluation)
            ):
                reasons.append(
                    "certification-suite evidence does not bind candidate evaluation evidence"
                )

    evidence_by_id: dict[str, CheckEvidence] = {}
    for evidence in check_evidence:
        if evidence.check_id in evidence_by_id:
            reasons.append(f"duplicate check evidence for {evidence.check_id!r}")
            continue
        evidence_by_id[evidence.check_id] = evidence

    for check in policy.checks:
        if not check.required:
            continue
        evidence = evidence_by_id.get(check.check_id)
        if evidence is None:
            reasons.append(f"required check {check.check_id!r} has no evidence")
        elif not evidence.passed:
            reasons.append(
                f"required check {check.check_id!r} did not pass (status={evidence.status.value})"
            )

    if not release_artifacts:
        reasons.append("at least one content-addressed release artifact is required")
    if reasons:
        raise ReleaseCandidateBlocked(reasons)

    assert evaluation is not None
    return ReleaseCandidate(
        candidate_id=candidate_id,
        source_revision=source_revision,
        policy=policy,
        artifacts=release_artifacts,
        checks=check_evidence,
        evaluation=evaluation,
        certification_suite=certification_suite,
        attributes=tuple(attributes),
    )


__all__ = [
    "ReleaseCandidateBlocked",
    "evaluation_evidence_from_suite",
    "produce_release_candidate",
]
