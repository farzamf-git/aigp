"""Privacy-safe lifecycle evidence envelope."""

from __future__ import annotations

from dataclasses import dataclass
from datetime import UTC, datetime

from agentic_harness_delivery.deployment.contracts.plans import LifecycleAction
from agentic_harness_delivery.deployment.contracts.results import LifecycleStatus


@dataclass(frozen=True, slots=True)
class LifecycleEvidence:
    """Content-free evidence emitted around a deployment lifecycle action."""

    plan_id: str
    plan_digest: str
    step_id: str
    action: LifecycleAction
    resource_ref: str
    principal_ref: str
    principal_arn: str
    account_id: str
    environment: str
    change_ref: str
    authentication_request_id: str
    approval_request_id: str | None
    trace_id: str
    status: LifecycleStatus
    occurred_at: datetime
    detail: str | None = None
    provider_request_ids: tuple[str, ...] = ()
    poll_attempts: int = 0
    runtime_platform_version: str | None = None
    runtime_compute_type: str | None = None
    capacity_provider_ref: str | None = None

    @classmethod
    def now(cls, **values) -> LifecycleEvidence:
        """Build evidence with a UTC timestamp."""
        return cls(occurred_at=datetime.now(UTC), **values)
