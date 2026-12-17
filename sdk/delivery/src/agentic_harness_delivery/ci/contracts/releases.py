"""Release policy and candidate contracts."""

from __future__ import annotations

from pydantic import Field, model_validator

from agentic_harness.shared.contracts import ImmutableSchema
from agentic_harness_delivery.ci.contracts.certification import (
    CertificationSuiteEvidence,
    CertificationSuitePolicy,
    evaluation_evidence_digest,
)
from agentic_harness_delivery.ci.contracts.evidence import (
    SAFE_ID_PATTERN,
    ArtifactEvidence,
    CheckEvidence,
    CICheck,
    EvaluationEvidence,
    EvidenceAttribute,
)


class ReleaseGatePolicy(ImmutableSchema):
    """The workload-supplied checks required in addition to evaluation."""

    policy_id: str = Field(min_length=1, max_length=256, pattern=SAFE_ID_PATTERN)
    checks: tuple[CICheck, ...] = ()
    certification_suite: CertificationSuitePolicy | None = None

    @model_validator(mode="after")
    def _unique_checks(self) -> ReleaseGatePolicy:
        check_ids = tuple(check.check_id for check in self.checks)
        if len(check_ids) != len(set(check_ids)):
            raise ValueError("release gate policy check_id values must be unique")
        return self


class ReleaseCandidate(ImmutableSchema):
    """Immutable release evidence emitted only by the release-candidate gate."""

    schema_version: str = Field(default="1", pattern=r"^[1-9][0-9]*$")
    candidate_id: str = Field(min_length=1, max_length=256, pattern=SAFE_ID_PATTERN)
    source_revision: str = Field(min_length=1, max_length=256)
    policy: ReleaseGatePolicy
    artifacts: tuple[ArtifactEvidence, ...] = Field(min_length=1)
    checks: tuple[CheckEvidence, ...] = ()
    evaluation: EvaluationEvidence
    certification_suite: CertificationSuiteEvidence | None = None
    attributes: tuple[EvidenceAttribute, ...] = ()

    @model_validator(mode="after")
    def _unique_evidence(self) -> ReleaseCandidate:
        artifact_ids = tuple(artifact.artifact_id for artifact in self.artifacts)
        if len(artifact_ids) != len(set(artifact_ids)):
            raise ValueError("release artifact_id values must be unique")
        check_ids = tuple(check.check_id for check in self.checks)
        if len(check_ids) != len(set(check_ids)):
            raise ValueError("release check_id values must be unique")
        if not self.evaluation.passed:
            raise ValueError("release candidate requires passing evaluation evidence")
        evidence_by_id = {evidence.check_id: evidence for evidence in self.checks}
        for check in self.policy.checks:
            evidence = evidence_by_id.get(check.check_id)
            if check.required and (evidence is None or not evidence.passed):
                raise ValueError(
                    f"release candidate requires passing evidence for {check.check_id!r}"
                )
        expected_suite = self.policy.certification_suite
        if expected_suite is None and self.certification_suite is not None:
            raise ValueError("certification-suite evidence requires release policy")
        if expected_suite is not None:
            if self.certification_suite is None:
                raise ValueError("release candidate requires certification-suite evidence")
            self.certification_suite.require_policy(expected_suite)
            if self.certification_suite.evaluation_evidence_digest != evaluation_evidence_digest(
                self.evaluation
            ):
                raise ValueError(
                    "certification-suite evidence does not bind candidate evaluation evidence"
                )
        return self

    @property
    def policy_id(self) -> str:
        """Return the embedded policy identifier for convenient indexing."""

        return self.policy.policy_id


__all__ = ["ReleaseCandidate", "ReleaseGatePolicy"]
