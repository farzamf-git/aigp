"""Plan and worker compatibility policy."""

from __future__ import annotations

from dataclasses import dataclass

from agentic_harness.execution.durable.errors import DurableValidationError


@dataclass(frozen=True, slots=True)
class CompatibilityPolicy:
    """Allow-listed plan versions and immutable worker release identity."""

    supported_plan_versions: frozenset[str]
    worker_build_id: str | None = None

    def validate_plan(self, plan_version: str) -> None:
        if plan_version not in self.supported_plan_versions:
            raise DurableValidationError(f"unsupported durable plan version: {plan_version}")

    def validate_worker(self) -> None:
        if self.worker_build_id is not None and not self.worker_build_id.strip():
            raise DurableValidationError("worker_build_id cannot be blank")


__all__ = ["CompatibilityPolicy"]
