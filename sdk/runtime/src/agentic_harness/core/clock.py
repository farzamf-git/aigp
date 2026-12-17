"""Injected time source for every window, lease, override, staleness and TTL rule.

Rules read time only through :class:`Clock` (plan rule G19), so tests pin the
instant with :class:`FixedClock` just before, at and just after each boundary
instead of sleeping or reading the wall clock.
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from typing import Protocol, runtime_checkable


@runtime_checkable
class Clock(Protocol):
    """Port for the current instant."""

    def now(self) -> datetime:
        """Return an aware UTC timestamp."""


@dataclass(frozen=True, slots=True)
class SystemClock:
    """Production clock backed by the host's UTC wall clock."""

    def now(self) -> datetime:
        return datetime.now(UTC)


@dataclass(frozen=True, slots=True)
class FixedClock:
    """Deterministic clock pinned to one aware UTC instant."""

    instant: datetime

    def __post_init__(self) -> None:
        if self.instant.tzinfo is None or self.instant.utcoffset() != timedelta(0):
            raise ValueError("FixedClock requires an aware UTC instant")

    def now(self) -> datetime:
        return self.instant

    def advanced(self, by: timedelta) -> FixedClock:
        """Return a new clock moved by ``by``; the original stays unchanged."""

        return FixedClock(self.instant + by)


__all__ = ["Clock", "FixedClock", "SystemClock"]
