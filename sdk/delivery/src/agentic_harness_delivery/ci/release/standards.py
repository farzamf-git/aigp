"""Provider-neutral production release standards."""

from __future__ import annotations

from pydantic import Field

from agentic_harness.shared.contracts import ImmutableSchema
from agentic_harness_delivery.ci.contracts.releases import ReleaseCandidate


class ReleaseStandard(ImmutableSchema):
    """Cross-workload requirements applied to every release candidate.

    Provider approval is adoption policy, not reusable CI policy. The adopter
    must therefore supply ``approved_evaluation_providers``. An empty set blocks
    validation rather than silently approving any provider.
    """

    standard_id: str = "agentic-release@v1"
    required_artifact_kinds: frozenset[str] = frozenset(
        {
            "dependency-lock",
            "deployment-template",
            "contract-catalog",
            "cyclonedx-sbom",
            "vulnerability-scan",
        }
    )
    required_check_ids: frozenset[str] = frozenset(
        {
            "repository-validation",
            "judge-evaluation",
            "managed-evaluation",
            "vulnerability-policy",
            "release-signing",
        }
    )
    approved_evaluation_providers: frozenset[str] = Field(default=frozenset())

    def validate_candidate(self, candidate: ReleaseCandidate) -> None:
        """Raise when artifact, check, or provider approval evidence is missing."""

        artifact_kinds = {artifact.kind for artifact in candidate.artifacts}
        missing_artifacts = self.required_artifact_kinds - artifact_kinds
        check_ids = {check.check_id for check in candidate.checks if check.passed}
        missing_checks = self.required_check_ids - check_ids
        attributes = {item.name: item.value for item in candidate.evaluation.attributes}
        provider = attributes.get("provider", "")
        reasons: list[str] = []
        if missing_artifacts:
            reasons.append("missing artifact kinds: " + ", ".join(sorted(missing_artifacts)))
        if missing_checks:
            reasons.append("missing passing checks: " + ", ".join(sorted(missing_checks)))
        if not self.approved_evaluation_providers:
            reasons.append("approved evaluation providers were not supplied by the adopter")
        elif provider not in self.approved_evaluation_providers:
            reasons.append(f"unapproved managed evaluation provider: {provider or 'missing'}")
        if reasons:
            raise ValueError("; ".join(reasons))


__all__ = ["ReleaseStandard"]
