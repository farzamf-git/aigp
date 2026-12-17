"""Reusable compilation profiles; applications may extend or replace them."""

from __future__ import annotations

from agentic_harness.shared.context.contracts import ContextTacticSpec

CONTEXT_PROFILES: dict[str, tuple[ContextTacticSpec, ...]] = {
    "exact-secure": (
        ContextTacticSpec(name="deterministic_compaction"),
        ContextTacticSpec(name="position_aware_rendering"),
    ),
    "rolling-conversation": (
        ContextTacticSpec(name="rolling_window", options={"max_fragments_per_slot": 12}),
        ContextTacticSpec(name="deterministic_compaction"),
        ContextTacticSpec(name="position_aware_rendering"),
    ),
    "structured-state": (
        ContextTacticSpec(name="deterministic_compaction"),
        ContextTacticSpec(name="position_aware_rendering"),
    ),
    "long-document": (
        ContextTacticSpec(name="reference_offloading", options={"threshold_tokens": 4_000}),
        ContextTacticSpec(name="deterministic_compaction", options={"max_string_chars": 32_000}),
        ContextTacticSpec(name="position_aware_rendering"),
    ),
    "retrieval": (
        ContextTacticSpec(name="relevance_ranking"),
        ContextTacticSpec(name="rolling_window", options={"max_fragments_per_slot": 8}),
        ContextTacticSpec(name="position_aware_rendering"),
    ),
}


def profile_tactics(name: str) -> tuple[ContextTacticSpec, ...]:
    """Return an immutable built-in profile or fail on a typo."""

    try:
        return CONTEXT_PROFILES[name]
    except KeyError as exc:
        raise ValueError(f"unknown context compilation profile: {name}") from exc


__all__ = ["CONTEXT_PROFILES", "profile_tactics"]
