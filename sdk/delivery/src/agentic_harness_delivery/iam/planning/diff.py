"""Deterministic IAM catalog diffing without AWS side effects."""

from __future__ import annotations

import json
from collections.abc import Iterable, Mapping
from typing import Any

from agentic_harness_delivery.iam.contracts import (
    IamChange,
    IamChangeKind,
    IamFinding,
    IamFindingSeverity,
    IamPlan,
    RoleSnapshot,
    RoleSpec,
    deep_thaw_json,
)
from agentic_harness_delivery.iam.documents import (
    iam_safe_description,
    inline_policy,
    inline_policy_name,
    trust_policy,
)
from agentic_harness_delivery.iam.validation import validate_catalog, validate_role


def _canonical(document: Mapping[str, Any]) -> str:
    return json.dumps(deep_thaw_json(document), sort_keys=True, separators=(",", ":"))


def plan_role(
    desired: RoleSpec,
    observed: RoleSnapshot | None,
    *,
    source_account: str,
) -> IamPlan:
    """Plan the convergent changes for one role."""

    findings = validate_role(desired)
    if not desired.policy_statements:
        return IamPlan(
            changes=(
                IamChange(
                    role_name=desired.name,
                    kind=IamChangeKind.NO_CHANGE,
                    reason="placeholder role is documented but not provisioned",
                ),
            ),
            findings=findings,
        )
    if observed is None:
        return IamPlan(
            changes=(
                IamChange(
                    role_name=desired.name,
                    kind=IamChangeKind.CREATE,
                    reason="desired role does not exist",
                ),
            ),
            findings=findings,
        )

    changes: list[IamChange] = []
    desired_trust = trust_policy(
        desired.assumed_by,
        principal_type=desired.trust_principal_type,
        source_account=source_account,
        actions=desired.trust_actions,
        conditions=desired.trust_conditions,
        source_arn_patterns=desired.source_arn_patterns,
        require_source_identity=desired.require_source_identity,
        source_identity_pattern=desired.source_identity_pattern,
        allowed_session_tag_keys=desired.allowed_session_tag_keys,
        transitive_session_tag_keys=desired.transitive_session_tag_keys,
    )
    if _canonical(desired_trust) != _canonical(observed.trust_policy):
        changes.append(
            IamChange(
                role_name=desired.name,
                kind=IamChangeKind.UPDATE_TRUST,
                reason="trust policy differs from the desired account-bound trust",
            )
        )

    observed_inline = dict(observed.inline_policies).get(inline_policy_name(desired))
    if observed_inline is None or _canonical(inline_policy(desired)) != _canonical(observed_inline):
        changes.append(
            IamChange(
                role_name=desired.name,
                kind=IamChangeKind.UPDATE_INLINE_POLICY,
                reason="inline policy differs from the desired catalog",
            )
        )

    observed_managed = {item.arn for item in observed.managed_policies}
    desired_managed = set(desired.managed_policy_arns)
    owned_managed = set(desired.owned_managed_policy_arns)
    stale_owned_managed = (observed_managed & owned_managed) - desired_managed
    if desired_managed - observed_managed or stale_owned_managed:
        changes.append(
            IamChange(
                role_name=desired.name,
                kind=IamChangeKind.UPDATE_MANAGED_POLICIES,
                reason="owned managed-policy attachments differ from the desired catalog",
            )
        )

    observed_boundary = observed.permissions_boundary_arn
    owned_boundaries = set(desired.owned_permissions_boundary_arns)
    boundary_change_allowed = observed_boundary is None or observed_boundary in owned_boundaries
    if desired.permissions_boundary_arn != observed_boundary and (
        desired.permissions_boundary_arn is not None or desired.remove_owned_permissions_boundary
    ):
        if not boundary_change_allowed:
            findings = (
                *findings,
                IamFinding(
                    code="iam.permissions_boundary_not_owned",
                    severity=IamFindingSeverity.ERROR,
                    role_name=desired.name,
                    statement_id="permissions-boundary",
                    message="observed permissions boundary is externally managed",
                    remediation=(
                        "preserve the boundary or add its exact ARN to the explicit "
                        "owned-boundary allowlist before replacing/removing it"
                    ),
                ),
            )
        else:
            changes.append(
                IamChange(
                    role_name=desired.name,
                    kind=IamChangeKind.UPDATE_PERMISSIONS_BOUNDARY,
                    reason="explicitly owned permissions boundary differs from desired state",
                )
            )
    elif (
        desired.permissions_boundary_arn is None
        and observed_boundary is not None
        and not desired.remove_owned_permissions_boundary
    ):
        # Absence is preserve, never an implicit delete.
        pass

    desired_description = iam_safe_description(desired.description)[:1000]
    desired_tags = dict(desired.tags)
    observed_tags = dict(observed.tags)
    if (
        desired_description != observed.description
        or desired.path != observed.path
        or (
            desired.maximum_session_seconds is not None
            and desired.maximum_session_seconds != observed.maximum_session_seconds
        )
        or any(observed_tags.get(key) != value for key, value in desired_tags.items())
        or any(
            key not in desired_tags
            for key in observed_tags
            if any(key.startswith(prefix) for prefix in desired.owned_tag_prefixes)
        )
    ):
        changes.append(
            IamChange(
                role_name=desired.name,
                kind=IamChangeKind.UPDATE_METADATA,
                reason="role description, path, session duration, or tags differ",
            )
        )

    if not changes:
        changes.append(
            IamChange(
                role_name=desired.name,
                kind=IamChangeKind.NO_CHANGE,
                reason="observed role matches the desired catalog",
            )
        )
    return IamPlan(changes=tuple(changes), findings=findings)


def plan_catalog(
    desired_roles: Iterable[RoleSpec],
    observed_roles: Mapping[str, RoleSnapshot],
    *,
    source_account: str,
    include_deletes: bool = False,
) -> IamPlan:
    """Plan a full catalog, with deletion opt-in to avoid accidental removal."""

    desired = tuple(desired_roles)
    changes: list[IamChange] = []
    findings = list(validate_catalog(desired))
    for role in desired:
        role_plan = plan_role(
            role,
            observed_roles.get(role.name),
            source_account=source_account,
        )
        changes.extend(role_plan.changes)
        findings.extend(role_plan.findings)
    if include_deletes:
        desired_names = {role.name for role in desired}
        for name in sorted(observed_roles.keys() - desired_names):
            changes.append(
                IamChange(
                    role_name=name,
                    kind=IamChangeKind.DELETE,
                    reason="observed managed role is absent from the desired catalog",
                )
            )
    return IamPlan(changes=tuple(changes), findings=tuple(findings))
