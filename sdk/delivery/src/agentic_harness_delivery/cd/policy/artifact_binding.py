"""Fail-closed policy for immutable deployable artifact binding."""

from __future__ import annotations

from agentic_harness_delivery.cd.contracts.models import (
    ArtifactBindingMode,
    CandidateDeployment,
    DeployableArtifact,
    SignedReleaseReference,
)
from agentic_harness_delivery.cd.policy.errors import PromotionPolicyError


def require_candidate_artifact_binding(
    *,
    release: SignedReleaseReference,
    candidate: CandidateDeployment,
    mode: ArtifactBindingMode,
) -> None:
    """Require the candidate to apply exactly the artifacts approved by CI.

    ``RELEASE_ID`` retains the historical release-level compatibility check.
    ``EXACT`` requires a non-empty CI declaration and a candidate report with
    the identical artifact IDs, immutable references, digests, and media types.
    """

    if mode is ArtifactBindingMode.RELEASE_ID:
        return
    if mode is not ArtifactBindingMode.EXACT:
        raise PromotionPolicyError(f"unsupported artifact binding mode {mode!r}")
    if not release.deployable_artifacts:
        raise PromotionPolicyError(
            "exact artifact binding requires CI-approved deployable artifacts"
        )
    if not candidate.applied_artifacts:
        raise PromotionPolicyError(
            "candidate did not report applied artifacts required by exact binding"
        )

    approved = _by_id(release.deployable_artifacts)
    applied = _by_id(candidate.applied_artifacts)
    missing = sorted(approved.keys() - applied.keys())
    extra = sorted(applied.keys() - approved.keys())
    changed = sorted(
        artifact_id
        for artifact_id in approved.keys() & applied.keys()
        if approved[artifact_id] != applied[artifact_id]
    )
    if missing or extra or changed:
        details = ", ".join(
            part
            for part in (
                f"missing={missing}" if missing else "",
                f"extra={extra}" if extra else "",
                f"changed={changed}" if changed else "",
            )
            if part
        )
        raise PromotionPolicyError(
            f"candidate artifacts do not match the approved deployables: {details}"
        )


def _by_id(
    artifacts: tuple[DeployableArtifact, ...],
) -> dict[str, DeployableArtifact]:
    return {artifact.artifact_id: artifact for artifact in artifacts}


__all__ = ["require_candidate_artifact_binding"]
