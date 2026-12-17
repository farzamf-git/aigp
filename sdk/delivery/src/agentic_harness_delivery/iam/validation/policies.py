"""Pure IAM policy validation with explicit evaluation-edge-case checks."""

from __future__ import annotations

from collections.abc import Iterable, Mapping
from typing import Any

from agentic_harness_delivery.iam.contracts import IamFinding, IamFindingSeverity, RoleSpec

PRIVILEGE_ESCALATION_ACTIONS = frozenset(
    {
        "iam:PutGroupPolicy",
        "iam:PutRolePolicy",
        "iam:PutUserPolicy",
        "iam:CreatePolicy",
        "iam:CreatePolicyVersion",
        "iam:AttachGroupPolicy",
        "iam:AttachRolePolicy",
        "iam:AttachUserPolicy",
    }
)


def _values(value: Any) -> tuple[str, ...]:
    if isinstance(value, str):
        return (value,)
    if isinstance(value, Iterable) and not isinstance(value, (bytes, Mapping)):
        return tuple(str(item) for item in value)
    return ()


def _finding(
    *,
    code: str,
    severity: IamFindingSeverity,
    role: RoleSpec,
    statement_id: str,
    message: str,
    remediation: str,
) -> IamFinding:
    return IamFinding(
        code=code,
        severity=severity,
        role_name=role.name,
        statement_id=statement_id,
        message=message,
        remediation=remediation,
    )


def _validate_for_all_values(
    role: RoleSpec,
    statement_id: str,
    condition: Mapping[str, Any],
) -> list[IamFinding]:
    findings: list[IamFinding] = []
    null_conditions = condition.get("Null", {})
    null_conditions = null_conditions if isinstance(null_conditions, Mapping) else {}
    for operator, entries in condition.items():
        if not str(operator).startswith("ForAllValues:") or not isinstance(entries, Mapping):
            continue
        for context_key in entries:
            if str(null_conditions.get(context_key, "")).lower() != "false":
                findings.append(
                    _finding(
                        code="iam.for_all_values_missing_null_guard",
                        severity=IamFindingSeverity.ERROR,
                        role=role,
                        statement_id=statement_id,
                        message=(f"{operator} on {context_key} is true for an absent/empty key"),
                        remediation=("add a Null condition with the same context key set to false"),
                    )
                )
    return findings


def validate_role(role: RoleSpec) -> tuple[IamFinding, ...]:
    """Return actionable least-privilege findings for one desired role."""

    findings: list[IamFinding] = []
    for index, statement in enumerate(role.policy_statements):
        statement_id = str(statement.get("Sid") or f"statement-{index}")
        actions = _values(statement.get("Action"))
        resources = _values(statement.get("Resource"))
        effect = str(statement.get("Effect", ""))
        condition = statement.get("Condition", {})
        condition = condition if isinstance(condition, Mapping) else {}

        if effect not in {"Allow", "Deny"}:
            findings.append(
                _finding(
                    code="iam.invalid_effect",
                    severity=IamFindingSeverity.ERROR,
                    role=role,
                    statement_id=statement_id,
                    message="statement effect must be Allow or Deny",
                    remediation="set an explicit IAM statement Effect",
                )
            )
        if not actions:
            findings.append(
                _finding(
                    code="iam.missing_action",
                    severity=IamFindingSeverity.ERROR,
                    role=role,
                    statement_id=statement_id,
                    message="statement has no actions",
                    remediation="declare the exact service actions required",
                )
            )
        if not resources:
            findings.append(
                _finding(
                    code="iam.missing_resource",
                    severity=IamFindingSeverity.ERROR,
                    role=role,
                    statement_id=statement_id,
                    message="statement has no resources",
                    remediation="declare the exact resource ARNs or a documented exception",
                )
            )

        if "iam:PassRole" in actions:
            if "*" in resources:
                findings.append(
                    _finding(
                        code="iam.passrole_wildcard",
                        severity=IamFindingSeverity.ERROR,
                        role=role,
                        statement_id=statement_id,
                        message="iam:PassRole must not use Resource '*'",
                        remediation=(
                            "scope PassRole to exact role ARNs or an intentionally bounded IAM path"
                        ),
                    )
                )
            string_equals = condition.get("StringEquals", {})
            string_equals = string_equals if isinstance(string_equals, Mapping) else {}
            if not string_equals.get("iam:PassedToService"):
                findings.append(
                    _finding(
                        code="iam.passrole_missing_service",
                        severity=IamFindingSeverity.WARNING,
                        role=role,
                        statement_id=statement_id,
                        message="iam:PassRole is not constrained by iam:PassedToService",
                        remediation=(
                            "add iam:PassedToService and, where supported, "
                            "iam:AssociatedResourceArn"
                        ),
                    )
                )

        if set(actions) & PRIVILEGE_ESCALATION_ACTIONS and "*" in resources:
            findings.append(
                _finding(
                    code="iam.policy_mutation_wildcard",
                    severity=IamFindingSeverity.ERROR,
                    role=role,
                    statement_id=statement_id,
                    message="IAM policy-mutation permissions are wildcard-scoped",
                    remediation="scope policy mutation to exact governed principals and policies",
                )
            )

        if effect == "Allow" and ("*" in actions or any(item.endswith(":*") for item in actions)):
            findings.append(
                _finding(
                    code="iam.wildcard_action",
                    severity=IamFindingSeverity.WARNING,
                    role=role,
                    statement_id=statement_id,
                    message="allow statement contains a wildcard action",
                    remediation="replace the wildcard with the exact required API actions",
                )
            )

        findings.extend(_validate_for_all_values(role, statement_id, condition))
    return tuple(findings)


def validate_catalog(roles: Iterable[RoleSpec]) -> tuple[IamFinding, ...]:
    """Validate a catalog and reject duplicate role names."""

    findings: list[IamFinding] = []
    seen: set[str] = set()
    for role in roles:
        if role.name in seen:
            findings.append(
                _finding(
                    code="iam.duplicate_role",
                    severity=IamFindingSeverity.ERROR,
                    role=role,
                    statement_id="catalog",
                    message="role name appears more than once in the catalog",
                    remediation="keep one authoritative RoleSpec per role name",
                )
            )
        seen.add(role.name)
        findings.extend(validate_role(role))
    return tuple(findings)
