"""Opaque identity and journey correlation carried into prompt evidence."""

from __future__ import annotations

from agentic_harness.shared.contracts import ImmutableSchema, SafeReference


class PromptEvidenceContext(ImmutableSchema):
    """Purpose-separated safe references supplied by the host composition."""

    references: tuple[SafeReference, ...] = ()


__all__ = ["PromptEvidenceContext"]
