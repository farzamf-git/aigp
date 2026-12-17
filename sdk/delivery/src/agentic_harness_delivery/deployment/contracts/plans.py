"""Immutable deployment, teardown, and rollback plans."""

from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass
from enum import StrEnum

from agentic_harness_delivery.deployment.contracts.json_values import (
    FrozenJsonValue,
    freeze_json_object,
)
from agentic_harness_delivery.deployment.contracts.resources import ResourceRef


class TeardownMode(StrEnum):
    """Lifecycle scope selected by an application operator."""

    SOFT = "soft"
    HARD = "hard"


class LifecycleAction(StrEnum):
    """Portable lifecycle actions executed through injected ports."""

    DEPLOY = "deploy"
    DELETE = "delete"
    RETAIN = "retain"
    RECONCILE = "reconcile"
    ROLLBACK = "rollback"
    DRAIN = "drain"
    WITHDRAW_ROUTING = "withdraw_routing"
    DRAIN_SESSIONS = "drain_sessions"
    WAIT_IN_FLIGHT = "wait_in_flight"
    DISABLE_PROTECTION = "disable_protection"


@dataclass(frozen=True, slots=True)
class PlanStep:
    """One deterministic lifecycle action."""

    step_id: str
    action: LifecycleAction
    resource: ResourceRef
    after: tuple[str, ...] = ()

    def __post_init__(self) -> None:
        if not self.step_id.strip():
            raise ValueError("step_id must not be empty")
        if len(self.after) != len(set(self.after)):
            raise ValueError("step dependencies must be unique")


@dataclass(frozen=True, slots=True)
class DeploymentPlan:
    """Ordered desired-state deployment plan."""

    plan_id: str
    application_id: str
    steps: tuple[PlanStep, ...]
    metadata: Mapping[str, FrozenJsonValue] = freeze_json_object({})

    def __post_init__(self) -> None:
        _validate_plan(self.plan_id, self.steps)
        object.__setattr__(
            self,
            "metadata",
            freeze_json_object(self.metadata, path=f"plan[{self.plan_id}].metadata"),
        )


@dataclass(frozen=True, slots=True)
class TeardownPlan:
    """Ordered destructive plan with an explicit soft/hard scope."""

    plan_id: str
    application_id: str
    mode: TeardownMode
    steps: tuple[PlanStep, ...]
    metadata: Mapping[str, FrozenJsonValue] = freeze_json_object({})

    def __post_init__(self) -> None:
        _validate_plan(self.plan_id, self.steps)
        object.__setattr__(
            self,
            "metadata",
            freeze_json_object(self.metadata, path=f"plan[{self.plan_id}].metadata"),
        )


def _validate_plan(plan_id: str, steps: tuple[PlanStep, ...]) -> None:
    if not plan_id.strip():
        raise ValueError("plan_id must not be empty")
    step_ids = tuple(step.step_id for step in steps)
    if len(step_ids) != len(set(step_ids)):
        raise ValueError("plan step ids must be unique")
    known = set(step_ids)
    completed: set[str] = set()
    for step in steps:
        missing = set(step.after) - known
        if missing:
            raise ValueError(
                f"plan step '{step.step_id}' has unknown dependencies: {sorted(missing)}"
            )
        out_of_order = set(step.after) - completed
        if out_of_order:
            raise ValueError(
                f"plan step '{step.step_id}' is ordered before dependencies: {sorted(out_of_order)}"
            )
        completed.add(step.step_id)
