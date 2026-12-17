"""The use-case binding's values and plan refusals (T8.12), shared by host.py's plan and the provisioning flow (T8.13).

``parameters`` builds the values only from the use-case record, its stage prefixes and budget role names and the
platform's own outputs, and refuses any value outside the template's pattern. ``plan_refusals`` is what the plan of a
binding change set refuses: a removal, any replacement, a change to a create-time-only property
(hookup_flow.change_set_results, the one owner of that rule) and any change to the machine client after it was added
(add-only on the shared pool). ``body`` is the rendered binding template (infra/tools/use_case_binding.py template
for host.py, the pinned object version for the flow).
"""

from __future__ import annotations

from typing import Any

from aigp_console_api.onboarding.hookup_flow import change_set_results, required_tags

# The binding stack's aigp:capability: the flow that creates it (np.toml np-provisioning). Not the kit's use-case
# capability, which would also require aigp:stage on every binding resource.
CAPABILITY = "provisioning"


class BindingRefused(ValueError):
    """A binding value or plan the render path refuses (fail closed)."""


def stack_name(use_case_id: str) -> str:
    return f"aigp-np-uc-{use_case_id}"


def stack_tags(environment: str) -> list[dict[str, str]]:
    """The binding change set's stack Tags: the tag policy's required tags (hookup_flow.required_tags, the one rule)."""
    return [{"Key": key, "Value": value} for key, value in sorted(required_tags(environment, CAPABILITY).items())]


def parameters(record, *, environment: str, prefixes: dict[str, str], budget_roles: list[str],
               platform: dict[str, str], body: dict[str, Any]) -> dict[str, str]:
    """The binding's values for one use case (``record``: a use_case_registry.UseCase). ``prefixes`` are the kit
    manifest's stage ResourcePrefixes, ``budget_roles`` its Runtime and KB role names, ``platform`` the platform
    outputs and Control values (boundary, keys, pool, resource server, hub models and budget, approver)."""
    declared = body["Parameters"]
    # The template's stages (one role parameter each, like use-case-key.yaml); the hub owns the stage list itself.
    stages = [name.removesuffix("StageRoleName").lower() for name in declared if name.endswith("StageRoleName")]
    if set(prefixes) != set(stages):
        raise BindingRefused(f"{record.id}: the kit must name the stages {stages}, not {sorted(prefixes)}")
    values = {
        "UseCaseId": record.id, "UseCaseRef": record.use_case_ref, "ApplicationRef": record.application_ref,
        "EnvironmentRef": f"environment:{environment}", "AuthorityScopeRef": record.environment_scope_ref(environment),
        **{f"{stage.capitalize()}ResourcePrefix": prefixes[stage] for stage in stages},
        **{f"{stage.capitalize()}StageRoleName": f"aigp-np-stage-{record.id}-{stage}" for stage in stages},
        "RepositoryName": f"aigp-np-{record.id}", "BudgetName": f"aigp-np-{record.id}",
        "BudgetTargetRoleNames": ",".join(budget_roles), **platform}
    if set(values) != set(declared):
        raise BindingRefused(f"{record.id}: binding values {sorted(set(values) ^ set(declared))} do not match the template")
    from agentic_harness_delivery.deployment.provisioning.cloudformation import (
        CloudFormationInput,
        validate_cloudformation_parameters,
    )
    try:
        validate_cloudformation_parameters(declared, tuple(CloudFormationInput(key=key, value=str(value))
                                                           for key, value in values.items()))
    except ValueError as error:
        raise BindingRefused(f"{record.id}: {error}") from error
    return {key: str(value) for key, value in values.items()}


def plan_refusals(changes: list[dict[str, Any]]) -> list[str]:
    """Why a binding change set (DescribeChangeSet ``Changes``) may not run; empty when it may."""
    found = [result.reason for result in change_set_results(changes) if result.status != "met"]
    for change in changes:
        resource = change.get("ResourceChange") or {}
        name, action = resource.get("LogicalResourceId", "?"), resource.get("Action")
        if action == "Remove":
            found.append(f"{name} would be removed")
        elif resource.get("Replacement", "False") != "False":
            found.append(f"{name} would be replaced ({resource.get('Replacement')})")
        elif action != "Add" and resource.get("ResourceType") == "AWS::Cognito::UserPoolClient":
            found.append(f"{name}: the machine client is add-only on the shared pool ({action})")
    return sorted(set(found))


__all__ = ["BindingRefused", "parameters", "plan_refusals", "stack_name"]
