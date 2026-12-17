"""Pure builders for trust and identity-policy documents."""

from __future__ import annotations

from typing import Any

from agentic_harness_delivery.iam.contracts import (
    RoleSpec,
    TrustAction,
    TrustCondition,
    TrustPrincipalType,
    deep_thaw_json,
)


def actions_of(spec: RoleSpec) -> list[str]:
    """Flatten every action across a role's statements, de-duplicated and sorted."""

    actions: set[str] = set()
    for statement in spec.policy_statements:
        raw = statement.get("Action", [])
        actions.update([raw] if isinstance(raw, str) else raw)
    return sorted(actions)


def trust_policy(
    assumed_by: str,
    *,
    principal_type: TrustPrincipalType = TrustPrincipalType.SERVICE,
    source_account: str | None = None,
    actions: tuple[TrustAction, ...] | None = None,
    conditions: tuple[TrustCondition, ...] = (),
    source_arn_patterns: tuple[str, ...] = (),
    require_source_identity: bool = False,
    source_identity_pattern: str = "opaque-*",
    allowed_session_tag_keys: tuple[str, ...] = (),
    transitive_session_tag_keys: tuple[str, ...] = (),
) -> dict[str, Any]:
    """Build a typed trust policy with optional confused-deputy protection."""

    if actions is None:
        if principal_type is TrustPrincipalType.FEDERATED:
            raise ValueError("federated trust requires an explicit web-identity or SAML action")
        actions = (TrustAction.ASSUME_ROLE,)
    statement: dict[str, Any] = {
        "Effect": "Allow",
        "Principal": {principal_type.value: assumed_by.format(account_id=source_account or "")},
        "Action": [action.value for action in actions],
    }
    condition_document: dict[str, dict[str, Any]] = {}
    for condition in conditions:
        values: Any = condition.values[0] if len(condition.values) == 1 else list(condition.values)
        condition_document.setdefault(condition.operator, {})[condition.key] = values
    if source_account and principal_type is TrustPrincipalType.SERVICE:
        string_equals = condition_document.setdefault("StringEquals", {})
        if "aws:SourceAccount" in string_equals:
            raise ValueError("aws:SourceAccount is owned by the source_account argument")
        string_equals["aws:SourceAccount"] = source_account
    if source_arn_patterns:
        if not source_account:
            raise ValueError("source ARN patterns require a resolved source account")
        arn_like = condition_document.setdefault("ArnLike", {})
        arn_like["aws:SourceArn"] = [
            pattern.format(account_id=source_account) for pattern in source_arn_patterns
        ]
    if require_source_identity:
        condition_document.setdefault("Null", {})["sts:SourceIdentity"] = "false"
        condition_document.setdefault("StringLike", {})["sts:SourceIdentity"] = (
            source_identity_pattern
        )
    if allowed_session_tag_keys:
        condition_document.setdefault("ForAllValues:StringEquals", {})["aws:TagKeys"] = list(
            allowed_session_tag_keys
        )
        condition_document.setdefault("Null", {})["aws:TagKeys"] = "false"
    if transitive_session_tag_keys:
        condition_document.setdefault("ForAllValues:StringEquals", {})["sts:TransitiveTagKeys"] = (
            list(transitive_session_tag_keys)
        )
        condition_document.setdefault("Null", {})["sts:TransitiveTagKeys"] = "false"
    if condition_document:
        statement["Condition"] = condition_document
    if len(statement["Action"]) == 1:
        statement["Action"] = statement["Action"][0]
    return {"Version": "2012-10-17", "Statement": [statement]}


def inline_policy(spec: RoleSpec) -> dict[str, Any]:
    """Build the desired inline policy document for a role."""

    return {
        "Version": "2012-10-17",
        "Statement": deep_thaw_json(spec.policy_statements),
    }


def inline_policy_name(spec: RoleSpec) -> str:
    """Return the stable inline policy name attached to a role."""

    return f"{spec.name}-inline"


def iam_safe_description(text: str) -> str:
    """Coerce text to IAM's accepted description character set."""

    replacements = {
        "\u2014": "-",
        "\u2013": "-",
        "\u2022": "*",
        "\u2192": "->",
        "\u2018": "'",
        "\u2019": "'",
        "\u201c": '"',
        "\u201d": '"',
    }
    for invalid, replacement in replacements.items():
        text = text.replace(invalid, replacement)
    return "".join(
        character
        for character in text
        if character in "\t\n\r"
        or "\u0020" <= character <= "\u007e"
        or "\u00a1" <= character <= "\u00ff"
    )
