"""Compatibility facade for Identity-owned evidence projection."""

from agentic_harness.shared.identity.audit.evidence import (
    IdentityEvidenceProvider,
    IdentityEvidencePublisher,
)

__all__ = ["IdentityEvidenceProvider", "IdentityEvidencePublisher"]
