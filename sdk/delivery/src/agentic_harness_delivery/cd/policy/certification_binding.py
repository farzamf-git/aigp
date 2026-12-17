"""Fail-closed binding policy for release certification evidence."""

from __future__ import annotations

from agentic_harness_delivery.cd.contracts.models import SignedReleaseReference
from agentic_harness_delivery.cd.policy.errors import PromotionPolicyError


def require_release_certification_binding(
    *,
    release: SignedReleaseReference,
    required: bool,
) -> None:
    """Verify the exact certification tuple carried by ``release``.

    The release verifier remains responsible for signature and evidence-object
    verification. This pure policy check prevents promotion when the signed
    tuple is absent or points at another source or release artifact. A
    supplied tuple is always checked, even for compatibility
    policies that do not yet require one.
    """

    binding = release.certification_suite
    if binding is None:
        if required:
            raise PromotionPolicyError("promotion requires an exact certification-suite binding")
        return

    mismatches: list[str] = []
    if binding.source_revision != release.source_revision:
        mismatches.append("source_revision")
    if binding.release_artifact_digest != release.artifact_digest:
        mismatches.append("release_artifact_digest")
    if mismatches:
        raise PromotionPolicyError(
            "certification suite does not match the signed release: " + ", ".join(mismatches)
        )


__all__ = ["require_release_certification_binding"]
