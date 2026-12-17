"""Compatibility facade for the canonical evidence catalog."""

from agentic_harness.shared.observability.evidence.catalog import (
    CANONICAL_EVENTS,
    CanonicalEventDefinition,
    CanonicalEventName,
    canonical_event_definition,
)

__all__ = [
    "CANONICAL_EVENTS",
    "CanonicalEventDefinition",
    "CanonicalEventName",
    "canonical_event_definition",
]
