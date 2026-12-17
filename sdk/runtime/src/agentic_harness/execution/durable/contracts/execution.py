"""Stable execution identity and lifecycle references."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum

from agentic_harness.execution.durable.errors import DurableValidationError


def _required(value: str, field: str) -> None:
    if not value or not value.strip():
        raise DurableValidationError(f"{field} must be a non-empty opaque reference")


class ExecutionStatus(StrEnum):
    """Backend-neutral durable execution states."""

    PENDING = "pending"
    RUNNING = "running"
    SUSPENDED = "suspended"
    CANCELLING = "cancelling"
    CANCELLED = "cancelled"
    COMPENSATING = "compensating"
    COMPLETED = "completed"
    FAILED = "failed"
    DEAD_LETTERED = "dead_lettered"
    EXPIRED = "expired"


TERMINAL_STATUSES = frozenset(
    {
        ExecutionStatus.CANCELLED,
        ExecutionStatus.COMPLETED,
        ExecutionStatus.FAILED,
        ExecutionStatus.DEAD_LETTERED,
        ExecutionStatus.EXPIRED,
    }
)


@dataclass(frozen=True, slots=True)
class DurableExecutionCommand:
    """Start command carrying references and digests, never credentials/content."""

    execution_id: str
    application_ref: str
    tenant_ref: str
    authority_ref: str
    authority_version: int
    plan_ref: str
    plan_version: str
    plan_digest: str
    journey_ref: str
    request_digest: str
    idempotency_key: str | None = None

    def __post_init__(self) -> None:
        for field in (
            "execution_id",
            "application_ref",
            "tenant_ref",
            "authority_ref",
            "plan_ref",
            "plan_version",
            "plan_digest",
            "journey_ref",
            "request_digest",
        ):
            _required(getattr(self, field), field)
        if self.authority_version < 1:
            raise DurableValidationError("authority_version must be >= 1")
        if self.idempotency_key is not None:
            _required(self.idempotency_key, "idempotency_key")

    @property
    def effective_idempotency_key(self) -> str:
        """Return the explicit key or stable execution identity."""

        return self.idempotency_key or self.execution_id


@dataclass(frozen=True, slots=True)
class ExecutionRef:
    """Opaque reference returned by every backend."""

    execution_id: str
    backend: str
    plan_version: str
    status: ExecutionStatus
    workflow_id: str | None = None
    run_id: str | None = None

    def __post_init__(self) -> None:
        _required(self.execution_id, "execution_id")
        _required(self.backend, "backend")
        _required(self.plan_version, "plan_version")


__all__ = [
    "DurableExecutionCommand",
    "ExecutionRef",
    "ExecutionStatus",
    "TERMINAL_STATUSES",
]
