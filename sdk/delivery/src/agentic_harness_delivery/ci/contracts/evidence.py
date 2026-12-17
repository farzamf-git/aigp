"""Immutable, provider-neutral CI evidence contracts."""

from __future__ import annotations

from enum import StrEnum

from pydantic import Field, model_validator

from agentic_harness.shared.contracts import ImmutableSchema

SAFE_ID_PATTERN = r"^[a-zA-Z0-9][a-zA-Z0-9_.:/@+-]{0,255}$"
HEX_DIGEST_PATTERN = r"^[0-9a-f]{32,128}$"


class CheckStatus(StrEnum):
    """Normalized outcome of a CI check."""

    PASSED = "passed"
    FAILED = "failed"
    ERROR = "error"
    SKIPPED = "skipped"


class EvidenceAttribute(ImmutableSchema):
    """One bounded, content-free attribute attached to CI evidence."""

    name: str = Field(min_length=1, max_length=128, pattern=SAFE_ID_PATTERN)
    value: str = Field(min_length=1, max_length=1024)


class ArtifactEvidence(ImmutableSchema):
    """Content-addressed evidence produced or verified by CI."""

    artifact_id: str = Field(min_length=1, max_length=256, pattern=SAFE_ID_PATTERN)
    kind: str = Field(min_length=1, max_length=128, pattern=SAFE_ID_PATTERN)
    digest: str = Field(pattern=HEX_DIGEST_PATTERN)
    digest_algorithm: str = Field(
        default="sha256",
        min_length=1,
        max_length=32,
        pattern=r"^[a-z0-9][a-z0-9_-]{0,31}$",
    )
    location: str | None = Field(default=None, min_length=1, max_length=2048)
    media_type: str | None = Field(default=None, min_length=1, max_length=256)


class CICheck(ImmutableSchema):
    """A generic check declared by a workload's CI policy."""

    check_id: str = Field(min_length=1, max_length=256, pattern=SAFE_ID_PATTERN)
    description: str = Field(min_length=1, max_length=1024)
    required: bool = True


class CheckEvidence(ImmutableSchema):
    """Immutable result and supporting artifacts for one declared CI check."""

    check_id: str = Field(min_length=1, max_length=256, pattern=SAFE_ID_PATTERN)
    status: CheckStatus
    summary: str = Field(min_length=1, max_length=2048)
    artifacts: tuple[ArtifactEvidence, ...] = ()
    attributes: tuple[EvidenceAttribute, ...] = ()

    @property
    def passed(self) -> bool:
        """Return whether this check produced passing evidence."""

        return self.status is CheckStatus.PASSED


class EvaluationEvidence(ImmutableSchema):
    """Normalized proof that an evaluation suite executed and passed or failed."""

    suite: str = Field(min_length=1, max_length=256)
    status: CheckStatus
    total_runs: int = Field(ge=1)
    passed_runs: int = Field(ge=0)
    total_evaluations: int = Field(ge=1)
    passed_evaluations: int = Field(ge=0)
    mean_score: float = Field(ge=0.0, le=1.0)
    failed_run_ids: tuple[str, ...] = ()
    artifacts: tuple[ArtifactEvidence, ...] = ()
    attributes: tuple[EvidenceAttribute, ...] = ()

    @model_validator(mode="after")
    def _validate_counts_and_status(self) -> EvaluationEvidence:
        if self.passed_runs > self.total_runs:
            raise ValueError("passed_runs cannot exceed total_runs")
        if self.passed_evaluations > self.total_evaluations:
            raise ValueError("passed_evaluations cannot exceed total_evaluations")
        fully_passed = (
            self.passed_runs == self.total_runs
            and self.passed_evaluations == self.total_evaluations
            and not self.failed_run_ids
        )
        if self.status is CheckStatus.PASSED and not fully_passed:
            raise ValueError("passing evaluation evidence must have no failed runs or evaluations")
        if self.status is not CheckStatus.PASSED and fully_passed:
            raise ValueError("fully passing evaluation counts require passed status")
        return self

    @property
    def passed(self) -> bool:
        """Return whether the evaluation gate produced passing evidence."""

        return self.status is CheckStatus.PASSED


__all__ = [
    "ArtifactEvidence",
    "CICheck",
    "CheckEvidence",
    "CheckStatus",
    "EvaluationEvidence",
    "EvidenceAttribute",
    "HEX_DIGEST_PATTERN",
    "SAFE_ID_PATTERN",
]
