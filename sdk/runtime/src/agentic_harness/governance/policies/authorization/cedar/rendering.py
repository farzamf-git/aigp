"""Safe Cedar policy rendering for native AgentCore Gateway authorization."""

import re

from agentic_harness.governance.policies.contracts import (
    CedarPolicySpec,
    CedarPrincipalType,
    PolicyEnforcementMode,
)

# No "*": a wildcard literal must never widen a match (a "*" principal would permit everyone).
_SAFE_CEDAR_LITERAL = re.compile(r"^[^\x00-\x1f\x7f\"\\*]+$")


def _literal(value: str, *, label: str) -> str:
    """Accept only bounded Cedar string-literal content; never repair input."""

    normalized = value.strip()
    if not normalized or not _SAFE_CEDAR_LITERAL.fullmatch(normalized):
        raise ValueError(f"{label} contains unsafe Cedar string-literal content")
    return normalized


def _principal_condition(principal_ids: tuple[str, ...], claim: str | None = None) -> str:
    """Exact principal IDs only (``==``, never ``like``): the entity ID (the JWT ``sub``), or with ``claim`` that
    JWT claim's tag (example-policies-principal.html: every claim is a string tag on the OAuthUser)."""
    if not principal_ids:
        return ""
    subject = "principal.id" if claim is None else f'principal.getTag("{_literal(claim, label="claim")}")'
    matches = " || ".join(
        f'{subject} == "{_literal(principal_id, label="principal_id")}"'
        for principal_id in principal_ids
    )
    if claim is not None:
        matches = f'principal.hasTag("{claim}") && ({matches})'
    return f"\nwhen {{ {matches} }}"


def gateway_cedar_policy(
    *,
    name: str,
    gateway_arn: str,
    actions: tuple[str, ...],
    principal_type: CedarPrincipalType,
    principal_id_patterns: tuple[str, ...] = (),
    enforcement_mode: PolicyEnforcementMode = PolicyEnforcementMode.LOG_ONLY,
    target_contract_refs: tuple[str, ...] = (),
    principal_claim: str | None = None,
) -> CedarPolicySpec:
    """Render an exact-resource, exact-action native Gateway permit."""

    if not actions:
        raise ValueError("at least one exact gateway action is required")
    safe_gateway_arn = _literal(gateway_arn, label="gateway_arn")
    if not safe_gateway_arn.startswith("arn:"):
        raise ValueError("gateway_arn must be an ARN")
    quoted_actions = ",\n        ".join(
        f'AgentCore::Action::"{_literal(action, label="action")}"' for action in actions
    )
    statement = (
        "permit(\n"
        f"    principal is {principal_type.value},\n"
        "    action in [\n"
        f"        {quoted_actions}\n"
        "    ],\n"
        f'    resource == AgentCore::Gateway::"{safe_gateway_arn}"\n'
        f"){_principal_condition(principal_id_patterns, principal_claim)};"
    )
    return CedarPolicySpec(
        name=name,
        statement=statement,
        enforcement_mode=enforcement_mode,
        target_contract_refs=target_contract_refs,
    )


def gateway_action_group_cedar_policy(
    *,
    name: str,
    gateway_arn: str,
    action_group: str,
    principal_type: CedarPrincipalType,
    principal_id_patterns: tuple[str, ...] = (),
    enforcement_mode: PolicyEnforcementMode = PolicyEnforcementMode.LOG_ONLY,
    target_contract_refs: tuple[str, ...] = (),
) -> CedarPolicySpec:
    """Render a permit for a Gateway target action-group parent."""

    safe_gateway_arn = _literal(gateway_arn, label="gateway_arn")
    if not safe_gateway_arn.startswith("arn:"):
        raise ValueError("gateway_arn must be an ARN")
    safe_action_group = _literal(action_group, label="action_group")
    statement = (
        "permit(\n"
        f"    principal is {principal_type.value},\n"
        f'    action in AgentCore::Action::"{safe_action_group}",\n'
        f'    resource == AgentCore::Gateway::"{safe_gateway_arn}"\n'
        f"){_principal_condition(principal_id_patterns)};"
    )
    return CedarPolicySpec(
        name=name,
        statement=statement,
        enforcement_mode=enforcement_mode,
        target_contract_refs=target_contract_refs,
    )


def gateway_tool_cedar_policy(
    *,
    name: str,
    gateway_arn: str,
    tool_actions: tuple[str, ...],
    principal_type: CedarPrincipalType,
    principal_id_patterns: tuple[str, ...] = (),
    enforcement_mode: PolicyEnforcementMode = PolicyEnforcementMode.LOG_ONLY,
    target_contract_refs: tuple[str, ...] = (),
) -> CedarPolicySpec:
    """Compatibility wrapper for MCP/API tool action permits."""

    return gateway_cedar_policy(
        name=name,
        gateway_arn=gateway_arn,
        actions=tool_actions,
        principal_type=principal_type,
        principal_id_patterns=principal_id_patterns,
        enforcement_mode=enforcement_mode,
        target_contract_refs=target_contract_refs,
    )
