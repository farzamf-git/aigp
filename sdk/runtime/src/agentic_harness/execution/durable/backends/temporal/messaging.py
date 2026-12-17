"""Allow-listed Temporal memo content."""

from __future__ import annotations

from typing import Any

from agentic_harness.shared.observability import JourneyContinuation

TEMPORAL_CONTINUATION_MEMO_KEY = "agentic.journey.continuation"
_CONTINUATION_FIELDS = frozenset(
    {
        "schema_id",
        "journey_id",
        "session_id",
        "application_ref",
        "phase",
        "attempt",
        "continuation_ref",
        "predecessor",
    }
)


def continuation_memo(
    continuation: JourneyContinuation | None,
) -> dict[str, dict[str, Any]]:
    if continuation is None:
        return {}
    payload = continuation.model_dump(mode="json")
    unexpected = set(payload) - _CONTINUATION_FIELDS
    if unexpected:
        raise ValueError("journey continuation contains non-correlation fields")
    return {TEMPORAL_CONTINUATION_MEMO_KEY: payload}


__all__ = ["TEMPORAL_CONTINUATION_MEMO_KEY", "continuation_memo"]
