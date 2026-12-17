"""Projection of durable execution records into temporal policy history."""

from __future__ import annotations

from collections.abc import Iterable, Mapping
from datetime import datetime
from typing import Protocol

from agentic_harness.governance.policies.temporal.policy import InvocationEvent


class DurableInvocationRecord(Protocol):
    """Minimal durable record shape required by temporal authorization."""

    action: str
    started_at: datetime
    completed_at: datetime | None
    error: object | None


class TemporalHistoryProjector:
    """Map application durable records to reusable invocation events.

    Applications own the source action vocabulary and provide the explicit
    source-to-policy mapping. The platform owns filtering and success/timestamp
    semantics so each consumer does not rebuild temporal history differently.
    """

    def __init__(self, action_map: Mapping[str, str]) -> None:
        self._action_map = dict(action_map)

    def project(
        self,
        records: Iterable[DurableInvocationRecord],
    ) -> tuple[InvocationEvent, ...]:
        """Return policy events for mapped records, preserving source order."""

        events: list[InvocationEvent] = []
        for record in records:
            action = self._action_map.get(record.action)
            if action is None:
                continue
            events.append(
                InvocationEvent(
                    action=action,
                    at=record.completed_at or record.started_at,
                    succeeded=record.error is None and record.completed_at is not None,
                )
            )
        return tuple(events)
