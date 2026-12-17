"""Generic external-wait and resume contracts."""

from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime

from agentic_harness.execution.durable.errors import DurableValidationError


@dataclass(frozen=True, slots=True)
class ExternalWait:
    """Opaque wait state; the owning capability retains decision/content data."""

    execution_id: str
    step_id: str
    reason: str
    external_ref: str
    expires_at: datetime
    idempotency_key: str

    def __post_init__(self) -> None:
        if self.expires_at.tzinfo is None:
            raise DurableValidationError("expires_at must be timezone-aware")


@dataclass(frozen=True, slots=True)
class ResumeCommand:
    """Idempotent request to resume from an externally resolved wait."""

    execution_id: str
    external_ref: str
    resolution_ref: str
    resolution_version: int
    idempotency_key: str
    request_digest: str
    journey_ref: str | None = None

    def __post_init__(self) -> None:
        if self.resolution_version < 1:
            raise DurableValidationError("resolution_version must be >= 1")


__all__ = ["ExternalWait", "ResumeCommand"]
