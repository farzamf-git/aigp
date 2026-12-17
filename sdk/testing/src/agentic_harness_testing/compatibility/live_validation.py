"""Behavior-preserving projection from an existing step catalog.

This module intentionally does not import ``scripts.live_validation``. The
application compatibility layer supplies legacy definitions and selected IDs as
values, keeping the reusable package independent of Consumer code.
"""

from __future__ import annotations

from collections.abc import Mapping, Sequence
from typing import Any

from agentic_harness_testing.contracts import (
    CertificationPlan,
    CleanupRequirement,
    PlanRequest,
    ProbeBudget,
    ProbeDefinition,
    ResourceScope,
    RunnerKind,
    SideEffectClass,
)


def probe_from_legacy_definition(
    definition: Any,
    *,
    owner: str,
) -> ProbeDefinition:
    """Project one legacy step definition into the public probe contract."""

    mutates_aws = bool(getattr(definition, "mutates_aws", False))
    return ProbeDefinition(
        probe_id=str(definition.step_id),
        title=str(definition.title),
        owner=owner,
        phase=str(definition.phase),
        dependencies=tuple(str(item) for item in definition.dependencies),
        runner_kind=RunnerKind.ADAPTER,
        runner_ref=f"legacy:{definition.step_id}",
        side_effect=(SideEffectClass.AWS_MUTATION if mutates_aws else SideEffectClass.READ_ONLY),
        always_run=bool(getattr(definition, "always_run", False)),
        continue_on_degraded=bool(getattr(definition, "continue_on_degraded", False)),
        cost_class=str(getattr(definition, "cost", "none")),
        resource_scope=ResourceScope.EXTERNAL if mutates_aws else ResourceScope.NONE,
        cleanup=CleanupRequirement.OPTIONAL if mutates_aws else CleanupRequirement.NONE,
        concurrency_key=f"legacy:{definition.step_id}" if mutates_aws else None,
        budget=ProbeBudget(),
    )


def plan_from_legacy_selection(
    *,
    profile: str,
    definitions: Mapping[str, Any],
    selected_step_ids: Sequence[str],
    source_fingerprint: str,
    owner: str = "application-live-validation",
    apply: bool = False,
    strict: bool = False,
) -> CertificationPlan:
    """Create an immutable plan from an already-selected legacy step list."""

    selected = tuple(str(step_id) for step_id in selected_step_ids)
    unknown = tuple(step_id for step_id in selected if step_id not in definitions)
    if unknown:
        raise ValueError(f"legacy selection contains unknown steps: {', '.join(unknown)}")
    request = PlanRequest(
        request_id=f"legacy-{profile}",
        profile=profile,
        selected_probe_ids=selected,
        apply=apply,
        strict=strict,
    )
    return CertificationPlan(
        plan_id=f"legacy-{profile}",
        request=request,
        probes=tuple(
            probe_from_legacy_definition(definitions[step_id], owner=owner) for step_id in selected
        ),
        source_fingerprint=source_fingerprint,
    )


def legacy_projection(plan: CertificationPlan) -> tuple[dict[str, object], ...]:
    """Return the legacy-comparable metadata projection used by parity tests."""

    return tuple(
        {
            "step_id": probe.probe_id,
            "title": probe.title,
            "phase": probe.phase,
            "dependencies": probe.dependencies,
            "mutates_aws": probe.mutates_aws,
            "always_run": probe.always_run,
            "cost": probe.cost_class,
        }
        for probe in plan.probes
    )
