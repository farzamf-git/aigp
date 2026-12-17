"""Compatibility facade for privacy-safe identity evidence context."""

from agentic_harness.shared.observability.context.identity import (
    IdentityEvidence,
    IdentityEvidenceProvider,
    current_identity_evidence,
    identity_evidence_scope,
)

__all__ = [
    "IdentityEvidence",
    "IdentityEvidenceProvider",
    "current_identity_evidence",
    "identity_evidence_scope",
]
