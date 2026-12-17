"""Policies capability extension point for application-neutral IAM validation."""

from __future__ import annotations

from collections.abc import Iterable, Mapping
from typing import Any, Protocol

from agentic_harness_delivery.iam.contracts import (
    IamFinding,
    RoleSpec,
    TrustAction,
    TrustPrincipalType,
    deep_freeze_json,
)


class IamValidationHook(Protocol):
    """A peer capability hook that contributes policy findings."""

    def __call__(self, role: RoleSpec) -> Iterable[IamFinding]:
        """Validate one desired role."""


def apply_validation_hooks(
    role: RoleSpec,
    hooks: Iterable[IamValidationHook],
) -> tuple[IamFinding, ...]:
    """Collect deterministic findings from optional policy integrations."""

    return tuple(finding for hook in hooks for finding in hook(role))


def _allow(
    sid: str,
    actions: tuple[str, ...],
    resources: tuple[str, ...],
    *,
    condition: Mapping[str, Any] | None = None,
) -> Mapping[str, Any]:
    statement: dict[str, Any] = {
        "Sid": sid,
        "Effect": "Allow",
        "Action": list(actions),
        "Resource": list(resources),
    }
    if condition:
        statement["Condition"] = dict(condition)
    return deep_freeze_json(statement)


def agentcore_policy_management_role(
    *,
    role_name: str,
    trusted_principal_arn: str,
    gateway_arns: tuple[str, ...],
    policy_engine_arns: tuple[str, ...],
    policy_arns: tuple[str, ...],
    policy_generation_arns: tuple[str, ...],
    gateway_execution_role_arns: tuple[str, ...],
    project_tag: str,
    kms_key_arns: tuple[str, ...] = (),
) -> RoleSpec:
    """Build a delivery-only role for AgentCore Policy and native rate limits.

    Creation/list APIs cannot be resource-scoped. Creation is bounded by a
    mandatory project request tag; post-create operations use exact resource
    families and the matching resource tag.
    """

    if (
        not gateway_arns
        or not policy_engine_arns
        or not policy_arns
        or not policy_generation_arns
        or not gateway_execution_role_arns
    ):
        raise ValueError(
            "policy management requires gateway, policy-engine, policy, "
            "policy-generation, and execution-role ARNs"
        )
    if not project_tag.strip():
        raise ValueError("project_tag is required")
    resource_condition = {"StringEquals": {"aws:ResourceTag/project": project_tag}}
    statements = [
        _allow(
            "CreateTaggedAgentCorePolicyEngine",
            (
                "bedrock-agentcore:CreatePolicyEngine",
                "bedrock-agentcore:TagResource",
            ),
            ("*",),
            condition={
                "StringEquals": {"aws:RequestTag/project": project_tag},
                "ForAllValues:StringEquals": {"aws:TagKeys": ["project"]},
                "Null": {"aws:TagKeys": "false"},
            },
        ),
        _allow(
            "DiscoverAgentCorePolicyEngines",
            (
                "bedrock-agentcore:ListPolicyEngines",
                "bedrock-agentcore:ListPolicyEngineSummaries",
            ),
            ("*",),
        ),
        _allow(
            "ManageTaggedAgentCorePolicyEngines",
            (
                "bedrock-agentcore:DeletePolicyEngine",
                "bedrock-agentcore:GetPolicyEngine",
                "bedrock-agentcore:GetPolicyEngineSummary",
                "bedrock-agentcore:UpdatePolicyEngine",
            ),
            policy_engine_arns,
            condition=resource_condition,
        ),
        # Policy and policy-generation child resources do not support
        # aws:ResourceTag. Their exact parent-scoped ARN families provide the
        # least-privilege boundary instead.
        _allow(
            "CreateAndListAgentCorePolicies",
            (
                "bedrock-agentcore:CreatePolicy",
                "bedrock-agentcore:ListPolicies",
                "bedrock-agentcore:ListPolicySummaries",
            ),
            policy_engine_arns,
        ),
        _allow(
            "ManageAgentCorePolicies",
            (
                "bedrock-agentcore:DeletePolicy",
                "bedrock-agentcore:GetPolicy",
                "bedrock-agentcore:GetPolicySummary",
                "bedrock-agentcore:UpdatePolicy",
            ),
            (*policy_engine_arns, *policy_arns),
        ),
        _allow(
            "StartAndListAgentCorePolicyGenerations",
            (
                "bedrock-agentcore:ListPolicyGenerations",
                "bedrock-agentcore:ListPolicyGenerationSummaries",
                "bedrock-agentcore:StartPolicyGeneration",
            ),
            policy_engine_arns,
        ),
        _allow(
            "ReadAgentCorePolicyGenerationAssets",
            (
                "bedrock-agentcore:GetPolicyGeneration",
                "bedrock-agentcore:GetPolicyGenerationSummary",
                "bedrock-agentcore:ListPolicyGenerationAssets",
            ),
            (*policy_engine_arns, *policy_generation_arns),
        ),
        _allow(
            "ManageTaggedGatewayGovernance",
            (
                "bedrock-agentcore:BatchPutGatewayRateLimits",
                "bedrock-agentcore:CreateGatewayRateLimit",
                "bedrock-agentcore:DeleteGatewayRateLimit",
                "bedrock-agentcore:GetGateway",
                "bedrock-agentcore:GetGatewayRateLimit",
                "bedrock-agentcore:GetGatewayTarget",
                "bedrock-agentcore:ListGatewayRateLimits",
                "bedrock-agentcore:ListGatewayTargets",
                "bedrock-agentcore:ManageResourceScopedPolicy",
                "bedrock-agentcore:UpdateGateway",
                "bedrock-agentcore:UpdateGatewayRateLimit",
            ),
            gateway_arns,
            condition=resource_condition,
        ),
        _allow(
            "ProbeTaggedGatewayPolicyRollout",
            ("bedrock-agentcore:InvokeGateway",),
            gateway_arns,
            condition=resource_condition,
        ),
        _allow(
            "PassExactGatewayExecutionRole",
            ("iam:PassRole",),
            gateway_execution_role_arns,
            condition={"StringEquals": {"iam:PassedToService": "bedrock-agentcore.amazonaws.com"}},
        ),
        _allow(
            "ReadExactGatewayExecutionRole",
            (
                "iam:GetRole",
                "iam:GetRolePolicy",
                "iam:ListAttachedRolePolicies",
                "iam:ListRolePolicies",
            ),
            gateway_execution_role_arns,
        ),
    ]
    if kms_key_arns:
        statements.extend(
            (
                _allow(
                    "CreateAgentCorePolicyEngineKeyGrant",
                    ("kms:CreateGrant",),
                    kms_key_arns,
                ),
                _allow(
                    "UseAgentCorePolicyEngineKey",
                    ("kms:Decrypt", "kms:GenerateDataKey"),
                    kms_key_arns,
                ),
                _allow(
                    "DescribeAgentCorePolicyEngineKey",
                    ("kms:DescribeKey",),
                    kms_key_arns,
                ),
            )
        )
    return RoleSpec(
        name=role_name,
        assumed_by=trusted_principal_arn,
        trust_principal_type=TrustPrincipalType.AWS,
        trust_actions=(TrustAction.ASSUME_ROLE, TrustAction.SET_SOURCE_IDENTITY),
        require_source_identity=True,
        source_identity_pattern="opaque-policy-*",
        description=(
            "Delivery-only role for bounded AgentCore Policy engines, policies, "
            "Gateway associations, native TPM/RPM controls, and rollout probes."
        ),
        policy_statements=tuple(statements),
        tags=(("agentic:owner", "policies"),),
    )
