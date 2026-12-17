"""Backend-neutral Temporal Activity policy contract."""

from __future__ import annotations

from dataclasses import dataclass


@dataclass(frozen=True, slots=True)
class ActivityPolicy:
    schedule_to_close_seconds: int = 900
    start_to_close_seconds: int = 600
    heartbeat_timeout_seconds: int = 60
    heartbeat_interval_seconds: int = 20
    maximum_attempts: int = 3
    non_retryable_failure_types: tuple[str, ...] = (
        "authorization",
        "budget",
        "contract",
        "validation",
        "unsupported_version",
    )

    def validate(self) -> None:
        if self.heartbeat_interval_seconds >= self.heartbeat_timeout_seconds:
            raise ValueError("heartbeat interval must be shorter than heartbeat timeout")
        if self.start_to_close_seconds > self.schedule_to_close_seconds:
            raise ValueError("start-to-close cannot exceed schedule-to-close")
        if self.maximum_attempts < 1:
            raise ValueError("maximum_attempts must be >= 1")


__all__ = ["ActivityPolicy"]
