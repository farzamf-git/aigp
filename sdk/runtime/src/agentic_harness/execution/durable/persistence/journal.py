"""Append-only privacy-safe execution journal."""

from __future__ import annotations

from dataclasses import dataclass, field
from datetime import UTC, datetime
from typing import Any


@dataclass(frozen=True, slots=True)
class JournalEvent:
    execution_id: str
    event: str
    recorded_at: datetime
    attributes: dict[str, Any] = field(default_factory=dict)


class ExecutionJournal:
    """Append-only local journal; production adapters provide atomic storage."""

    def __init__(self) -> None:
        self._events: list[JournalEvent] = []

    def append(
        self,
        execution_id: str,
        event: str,
        **attributes: Any,
    ) -> JournalEvent:
        entry = JournalEvent(
            execution_id=execution_id,
            event=event,
            recorded_at=datetime.now(UTC),
            attributes=dict(attributes),
        )
        self._events.append(entry)
        return entry

    def events(self, execution_id: str) -> tuple[JournalEvent, ...]:
        return tuple(event for event in self._events if event.execution_id == execution_id)


__all__ = ["ExecutionJournal", "JournalEvent"]
