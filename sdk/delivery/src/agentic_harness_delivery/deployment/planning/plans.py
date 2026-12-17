"""Plan builders over application-owned inventories."""

from __future__ import annotations

from collections.abc import Mapping
from typing import Any

from agentic_harness_delivery.deployment.contracts.plans import (
    DeploymentPlan,
    LifecycleAction,
    PlanStep,
    TeardownMode,
    TeardownPlan,
)
from agentic_harness_delivery.deployment.contracts.resources import ResourceInventory
from agentic_harness_delivery.deployment.planning.dependency_graph import DependencyGraph


def build_deployment_plan(inventory: ResourceInventory) -> DeploymentPlan:
    """Build a deterministic producer-before-consumer deployment plan."""
    ordered = DependencyGraph(inventory).deployment_order()
    steps = tuple(
        PlanStep(
            step_id=f"deploy:{resource.resource_id}",
            action=LifecycleAction.DEPLOY,
            resource=resource,
            after=tuple(f"deploy:{dependency}" for dependency in resource.depends_on),
        )
        for resource in ordered
    )
    return DeploymentPlan(
        plan_id=f"{inventory.application_id}:deploy",
        application_id=inventory.application_id,
        steps=steps,
    )


def build_teardown_plan(
    inventory: ResourceInventory,
    mode: TeardownMode | str,
    *,
    account_id: str | None = None,
    environment: str | None = None,
    metadata: Mapping[str, Any] | None = None,
) -> TeardownPlan:
    """Build a consumer-before-producer teardown plan."""
    selected_mode = TeardownMode(mode)
    ordered = DependencyGraph(inventory).teardown_order()
    selected = tuple(
        resource
        for resource in ordered
        if selected_mode is TeardownMode.HARD or not resource.retain_on_soft
    )
    selected_ids = {resource.resource_id for resource in selected}
    consumers: dict[str, list[str]] = {resource_id: [] for resource_id in selected_ids}
    for resource in selected:
        for dependency in resource.depends_on:
            if dependency in selected_ids:
                consumers[dependency].append(resource.resource_id)
    steps = tuple(
        PlanStep(
            step_id=f"delete:{resource.resource_id}",
            action=LifecycleAction.DELETE,
            resource=resource,
            after=tuple(f"delete:{consumer}" for consumer in consumers[resource.resource_id]),
        )
        for resource in selected
    )
    return TeardownPlan(
        plan_id=f"{inventory.application_id}:teardown:{selected_mode.value}",
        application_id=inventory.application_id,
        mode=selected_mode,
        steps=steps,
        metadata={
            key: value
            for key, value in {
                "account_id": account_id,
                "environment": environment,
                "resource_ids": list(inventory.resource_ids),
                **dict(metadata or {}),
            }.items()
            if value is not None
        },
    )
