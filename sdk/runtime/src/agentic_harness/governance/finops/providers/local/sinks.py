"""Thread-safe local append-only usage-event sink."""

from __future__ import annotations

from threading import RLock

from agentic_harness.governance.finops.contracts.models import UsageEvent


class InMemoryUsageSink:
    def __init__(self) -> None:
        self._lock = RLock()
        self.events: list[UsageEvent] = []

    def append(self, event: UsageEvent) -> None:
        with self._lock:
            self.events.append(event)
