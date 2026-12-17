"""Immutable certification-suite policy and evidence contracts."""

from __future__ import annotations

import hashlib
import json

from pydantic import Field

from agentic_harness.shared.contracts import ImmutableSchema
from agentic_harness_delivery.ci.contracts.evidence import EvaluationEvidence

_SHA256_PATTERN = r"^[0-9a-f]{64}$"


class CertificationSuitePolicy(ImmutableSchema):
    """Exact certification inputs required for one release candidate."""

    policy_id: str = Field(
        default="agentic-certification-suite@v1",
        min_length=1,
        max_length=256,
        pattern=r"^[a-zA-Z0-9][a-zA-Z0-9_.:/@+-]{0,255}$",
    )
    harness_plan_digest: str = Field(pattern=_SHA256_PATTERN)
    workload_adoption_digest: str = Field(pattern=_SHA256_PATTERN)
    source_fingerprint: str = Field(pattern=_SHA256_PATTERN)
    evaluation_evidence_digest: str = Field(pattern=_SHA256_PATTERN)


class CertificationSuiteEvidence(ImmutableSchema):
    """Content bindings proven by the CI certification-suite gate."""

    policy_id: str = Field(
        min_length=1,
        max_length=256,
        pattern=r"^[a-zA-Z0-9][a-zA-Z0-9_.:/@+-]{0,255}$",
    )
    harness_plan_digest: str = Field(pattern=_SHA256_PATTERN)
    workload_adoption_digest: str = Field(pattern=_SHA256_PATTERN)
    source_fingerprint: str = Field(pattern=_SHA256_PATTERN)
    evaluation_evidence_digest: str = Field(pattern=_SHA256_PATTERN)

    def require_policy(self, policy: CertificationSuitePolicy) -> None:
        """Fail unless this evidence exactly satisfies the expected suite."""

        if self.policy_id != policy.policy_id:
            raise ValueError("certification-suite policy identifier does not match")
        for field_name in (
            "harness_plan_digest",
            "workload_adoption_digest",
            "source_fingerprint",
            "evaluation_evidence_digest",
        ):
            if getattr(self, field_name) != getattr(policy, field_name):
                raise ValueError(
                    "certification-suite evidence does not match expected "
                    + field_name.replace("_", " ")
                )


def evaluation_evidence_digest(evaluation: EvaluationEvidence) -> str:
    """Return the canonical SHA-256 digest of normalized evaluation evidence."""

    canonical = json.dumps(
        evaluation.model_dump(mode="json"),
        sort_keys=True,
        separators=(",", ":"),
    )
    return hashlib.sha256(canonical.encode("utf-8")).hexdigest()


__all__ = [
    "CertificationSuiteEvidence",
    "CertificationSuitePolicy",
    "evaluation_evidence_digest",
]
