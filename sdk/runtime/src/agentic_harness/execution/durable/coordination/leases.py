"""Lease timing policy."""

from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime, timedelta


@dataclass(frozen=True, slots=True)
class LeasePolicy:
    """Configurable local claim lease duration."""

    duration: timedelta = timedelta(seconds=60)

    def expires_at(self, now: datetime) -> datetime:
        return now + self.duration

    def is_expired(self, expires_at: datetime, now: datetime) -> bool:
        return expires_at <= now


__all__ = ["LeasePolicy"]
