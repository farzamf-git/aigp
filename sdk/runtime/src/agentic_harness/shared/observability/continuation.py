"""Compatibility facade for journey continuation context."""

from agentic_harness.shared.observability.context.continuation import (
    JourneyContinuation,
    SpanContextReference,
    SpanLink,
    SpanLinkRelationship,
)

__all__ = [
    "JourneyContinuation",
    "SpanContextReference",
    "SpanLink",
    "SpanLinkRelationship",
]
