"""Deterministic simulation plans derived from application-owned role policies."""

from __future__ import annotations

from collections.abc import Mapping
from typing import Any

from agentic_harness_delivery.iam.contracts import (
    PolicySimulationDecision,
    PolicySimulationExpectation,
    PolicySimulationRequest,
    RoleSimulationPlan,
    RoleSpec,
)


def simulation_plan_for_role(
    role: RoleSpec,
    *,
    permissions_boundary_policy_documents: tuple[Mapping[str, Any], ...] = (),
    ordered_organization_policy_documents: tuple[tuple[Mapping[str, Any], ...], ...] = (),
) -> RoleSimulationPlan:
    """Build a bounded expected allow/deny matrix for every concrete statement.

    Each statement is simulated independently to avoid accidental action/resource
    cross products. Conditions contribute statement-local representative context
    values so two statements constraining the same key do not invalidate each
    other. Actions with provider-specific simulation resource shapes are split
    into separate requests. Callers can replace this generated plan when a policy
    requires scenario-specific context or a denial that cannot be inferred safely.
    """

    conditional_denies = tuple(
        (statement, *scenario)
        for statement in role.policy_statements
        if (scenario := _string_not_equals_deny_scenario(statement)) is not None
    )
    neutral_context = _merge_context_entries(
        *(neutral for _statement, neutral, _denied in conditional_denies)
    )
    requests: list[PolicySimulationRequest] = []
    expectations: list[PolicySimulationExpectation] = []
    for statement in role.policy_statements:
        actions = _values(statement.get("Action"))
        resources = _values(statement.get("Resource"))
        if not actions or not resources:
            continue
        if statement.get("Effect") == "Deny" and statement.get("Condition"):
            # Conditional denials require an application-supplied negative
            # scenario; inferring the inverse of arbitrary IAM operators is
            # unsafe and can turn a gate into false assurance.
            continue
        decision = (
            PolicySimulationDecision.ALLOWED
            if statement.get("Effect") == "Allow"
            else PolicySimulationDecision.EXPLICIT_DENY
        )
        context_entries = _merge_context_entries(
            neutral_context,
            _context_entries((statement,)),
        )
        actions_by_resources: dict[tuple[str, ...], list[str]] = {}
        for action in actions:
            simulation_resources = tuple(
                _simulation_resource(action, resource) for resource in resources
            )
            actions_by_resources.setdefault(simulation_resources, []).append(action)
        for simulation_resources, grouped_actions in actions_by_resources.items():
            requests.append(
                PolicySimulationRequest(
                    policy_source_arn=None,
                    actions=tuple(grouped_actions),
                    resources=simulation_resources,
                    context_entries=context_entries,
                    permissions_boundary_policy_documents=(permissions_boundary_policy_documents),
                    ordered_organization_policy_documents=(ordered_organization_policy_documents),
                )
            )
            expectations.extend(
                PolicySimulationExpectation(
                    action=action,
                    resource=resource,
                    decision=decision,
                )
                for action in grouped_actions
                for resource in simulation_resources
            )
    for statement, _neutral, denied_context in conditional_denies:
        actions = _values(statement.get("Action"))
        resources = _values(statement.get("Resource"))
        scenario_context = _merge_context_entries(
            neutral_context,
            denied_context,
            replace=True,
        )
        actions_by_resources: dict[tuple[str, ...], list[str]] = {}
        for action in actions:
            simulation_resources = tuple(
                _simulation_resource(action, resource) for resource in resources
            )
            actions_by_resources.setdefault(simulation_resources, []).append(action)
        for simulation_resources, grouped_actions in actions_by_resources.items():
            requests.append(
                PolicySimulationRequest(
                    policy_source_arn=None,
                    actions=tuple(grouped_actions),
                    resources=simulation_resources,
                    context_entries=scenario_context,
                    permissions_boundary_policy_documents=(permissions_boundary_policy_documents),
                    ordered_organization_policy_documents=(ordered_organization_policy_documents),
                )
            )
            expectations.extend(
                PolicySimulationExpectation(
                    action=action,
                    resource=resource,
                    decision=PolicySimulationDecision.EXPLICIT_DENY,
                )
                for action in grouped_actions
                for resource in simulation_resources
            )
    if not requests:
        raise ValueError(f"role {role.name} has no simulatable Action/Resource statements")
    return RoleSimulationPlan(requests=tuple(requests), expected=tuple(expectations))


def _values(value: Any) -> tuple[str, ...]:
    if isinstance(value, str):
        return (value,)
    if isinstance(value, (tuple, list)):
        return tuple(str(item) for item in value)
    return ()


def _simulation_resource(action: str, resource: str) -> str:
    """Return the IAM simulator's representative resource shape for an action."""

    if (
        action in {"logs:CreateLogStream", "logs:PutLogEvents"}
        and ":log-group:" in resource
        and not resource.endswith(":*")
    ):
        # IAM scopes stream writes through the log-group ARN ending ``:*``.
        # Simulating only the group ARN produces a false implicit deny even
        # when the policy correctly covers the group's streams.
        return f"{resource}:*"
    return resource


def _context_entries(
    statements: tuple[Mapping[str, Any], ...],
) -> tuple[tuple[str, str, tuple[str, ...]], ...]:
    collected: dict[str, tuple[str, bool, set[str]]] = {}
    for statement in statements:
        condition = statement.get("Condition", {})
        if not isinstance(condition, Mapping):
            continue
        for operator, entries in condition.items():
            if operator == "Null" or not isinstance(entries, Mapping):
                continue
            for key, raw in entries.items():
                value_type = _context_type(str(operator))
                requires_list = str(operator).startswith(
                    ("ForAllValues:", "ForAnyValue:")
                )
                existing_type, existing_requires_list, values = collected.setdefault(
                    str(key),
                    (value_type, requires_list, set()),
                )
                if existing_type != value_type:
                    raise ValueError(f"context key {key} has conflicting IAM value types")
                if requires_list and not existing_requires_list:
                    collected[str(key)] = (existing_type, True, values)
                values.update(_values(raw))
    return tuple(
        (
            key,
            (
                f"{value_type}List"
                if value_type == "string" and (requires_list or len(values) > 1)
                else value_type
            ),
            tuple(sorted(values)),
        )
        for key, (value_type, requires_list, values) in sorted(collected.items())
        if values
    )


def _context_type(operator: str) -> str:
    normalized = operator.split(":", 1)[-1]
    if normalized.startswith("Bool"):
        return "boolean"
    if normalized.startswith("Numeric"):
        return "numeric"
    if normalized.startswith("Date"):
        return "date"
    if normalized.startswith("IpAddress") or normalized.startswith("NotIpAddress"):
        return "ip"
    if normalized.startswith("Arn"):
        return "arn"
    if normalized.startswith("Binary"):
        return "binary"
    return "string"


def _string_not_equals_deny_scenario(
    statement: Mapping[str, Any],
) -> (
    tuple[
        tuple[tuple[str, str, tuple[str, ...]], ...],
        tuple[tuple[str, str, tuple[str, ...]], ...],
    ]
    | None
):
    """Return neutral and denied contexts for a bounded StringNotEquals deny."""

    if statement.get("Effect") != "Deny":
        return None
    condition = statement.get("Condition")
    if not isinstance(condition, Mapping) or set(condition) != {"StringNotEquals"}:
        return None
    neutral = _context_entries((statement,))
    if not neutral:
        return None
    denied = []
    for key, value_type, values in neutral:
        candidate = "agentic-iam-deny-canary"
        while candidate in values:
            candidate += "-x"
        denied.append((key, value_type, (candidate,)))
    return neutral, tuple(denied)


def _merge_context_entries(
    *groups: tuple[tuple[str, str, tuple[str, ...]], ...],
    replace: bool = False,
) -> tuple[tuple[str, str, tuple[str, ...]], ...]:
    """Merge deterministic simulation context, optionally replacing keys."""

    merged: dict[str, tuple[str, tuple[str, ...]]] = {}
    for group in groups:
        for key, value_type, values in group:
            existing = merged.get(key)
            if existing is not None and not replace and existing != (value_type, values):
                raise ValueError(f"context key {key} has conflicting simulation values")
            merged[key] = (value_type, values)
    return tuple((key, value_type, values) for key, (value_type, values) in sorted(merged.items()))
