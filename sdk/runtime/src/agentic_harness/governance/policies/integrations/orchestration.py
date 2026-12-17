"""Orchestration integration for stateful temporal policy."""

from collections.abc import Mapping

from agentic_harness.governance.policies.temporal import TemporalHistoryProjector


def temporal_history_projector(action_map: Mapping[str, str]) -> TemporalHistoryProjector:
    """Build the canonical durable-record projector for an orchestration graph."""

    return TemporalHistoryProjector(action_map)
