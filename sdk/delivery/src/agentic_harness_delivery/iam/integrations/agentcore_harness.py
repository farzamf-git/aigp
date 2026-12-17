"""Least-privilege IAM contracts for the GA AgentCore Harness capability.

The IAM Harness owns permission and trust mechanics only. AgentCore Runtime or
Orchestration providers own Harness configuration, version promotion, endpoint
selection, networking topology, tools, memory, and invocation behavior.
"""

from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass
from typing import Any, Literal

from agentic_harness_delivery.iam.contracts import RoleSpec, deep_freeze_json

AGENTCORE_HARNESS_CLOUDTRAIL_RESOURCE_TYPE = "AWS::BedrockAgentCore::Runtime"


def _statement(
    sid: str,
    actions: tuple[str, ...],
    resources: tuple[str, ...],
    *,
    condition: Mapping[str, Any] | None = None,
) -> Mapping[str, Any]:
    value: dict[str, Any] = {
        "Sid": sid,
        "Effect": "Allow",
        "Action": list(actions),
        "Resource": list(resources),
    }
    if condition:
        value["Condition"] = dict(condition)
    return deep_freeze_json(value)


@dataclass(frozen=True, slots=True)
class AgentCoreHarnessCallerRequirements:
    """Paired Harness/Runtime caller permissions and deployment guardrails."""

    statements: tuple[Mapping[str, Any], ...]
    cloudtrail_resource_type: str = AGENTCORE_HARNESS_CLOUDTRAIL_RESOURCE_TYPE

    def __post_init__(self) -> None:
        object.__setattr__(
            self,
            "statements",
            tuple(deep_freeze_json(statement) for statement in self.statements),
        )


def agentcore_harness_execution_role(
    *,
    role_name: str,
    harness_source_arn_patterns: tuple[str, ...],
    model_arns: tuple[str, ...],
    runtime_log_group_arns: tuple[str, ...],
    runtime_log_stream_arns: tuple[str, ...],
    memory_arns: tuple[str, ...] = (),
    gateway_arns: tuple[str, ...] = (),
    workload_identity_resources: tuple[str, ...] = (),
    oauth_credential_resources: tuple[str, ...] = (),
    oauth_secret_arns: tuple[str, ...] = (),
    managed_vpc_ecr_repository_arns: tuple[str, ...] = (),
    custom_ecr_repository_arns: tuple[str, ...] = (),
    network_mode: Literal["PUBLIC", "VPC"] = "PUBLIC",
    jwt_user_propagation: bool = False,
    pull_public_managed_image: bool = True,
) -> RoleSpec:
    """Build a service role for one bounded AgentCore Harness deployment.

    Managed memory, filesystem mounts, skills, Browser, Code Interpreter, and
    other optional providers are intentionally not inferred. Their owning
    provider profiles must contribute exact additional resources.
    """

    if not harness_source_arn_patterns:
        raise ValueError("Harness execution trust requires exact source ARN patterns")
    if not model_arns:
        raise ValueError("Harness execution requires at least one exact model ARN")
    if not runtime_log_group_arns:
        raise ValueError("Harness execution requires bounded Runtime log groups")
    if not runtime_log_stream_arns:
        raise ValueError("Harness execution requires bounded Runtime log streams")
    if bool(workload_identity_resources) != bool(oauth_credential_resources):
        raise ValueError(
            "Harness outbound OAuth requires both workload identity and "
            "credential-provider resource sets"
        )
    if oauth_credential_resources and not oauth_secret_arns:
        raise ValueError("Harness outbound OAuth requires exact credential secret ARNs")
    if jwt_user_propagation and not workload_identity_resources:
        raise ValueError("JWT user propagation requires exact workload identity resources")
    if network_mode not in {"PUBLIC", "VPC"}:
        raise ValueError("network_mode must be PUBLIC or VPC")
    if network_mode == "VPC" and not managed_vpc_ecr_repository_arns:
        raise ValueError("VPC Harness execution requires the managed-image ECR repository ARN")

    statements: list[Mapping[str, Any]] = [
        _statement(
            "InvokeConfiguredHarnessModels",
            ("bedrock:InvokeModel", "bedrock:InvokeModelWithResponseStream"),
            model_arns,
        ),
        _statement(
            "WriteHarnessRuntimeLogs",
            (
                "logs:CreateLogGroup",
                "logs:DescribeLogStreams",
            ),
            runtime_log_group_arns,
        ),
        _statement(
            "WriteHarnessRuntimeLogStreams",
            ("logs:CreateLogStream", "logs:PutLogEvents"),
            runtime_log_stream_arns,
        ),
        _statement(
            "DiscoverHarnessRuntimeLogs",
            ("logs:DescribeLogGroups", "logs:DescribeLogStreams"),
            ("*",),
        ),
        _statement(
            "ConfigureHarnessRuntimeLogDelivery",
            ("logs:PutResourcePolicy",),
            ("*",),
        ),
        _statement(
            "PublishHarnessTraces",
            (
                "xray:GetSamplingRules",
                "xray:GetSamplingTargets",
                "xray:PutTelemetryRecords",
                "xray:PutTraceSegments",
            ),
            ("*",),
        ),
        _statement(
            "PublishHarnessMetrics",
            ("cloudwatch:PutMetricData",),
            ("*",),
            condition={"StringEquals": {"cloudwatch:namespace": "bedrock-agentcore"}},
        ),
    ]
    if gateway_arns:
        statements.append(
            _statement(
                "InvokeConfiguredHarnessGateways",
                ("bedrock-agentcore:InvokeGateway",),
                gateway_arns,
            )
        )
    if memory_arns:
        statements.append(
            _statement(
                "UseConfiguredHarnessMemory",
                (
                    "bedrock-agentcore:CreateEvent",
                    "bedrock-agentcore:DeleteEvent",
                    "bedrock-agentcore:GetEvent",
                    "bedrock-agentcore:ListEvents",
                    "bedrock-agentcore:RetrieveMemoryRecords",
                ),
                memory_arns,
            )
        )
    if workload_identity_resources:
        workload_actions = ["bedrock-agentcore:GetWorkloadAccessToken"]
        if jwt_user_propagation:
            workload_actions.append("bedrock-agentcore:GetWorkloadAccessTokenForJWT")
        statements.append(
            _statement(
                "IssueHarnessWorkloadAccessToken",
                tuple(workload_actions),
                workload_identity_resources,
            )
        )
        statements.append(
            _statement(
                "ExchangeHarnessResourceOauthToken",
                ("bedrock-agentcore:GetResourceOauth2Token",),
                (*workload_identity_resources, *oauth_credential_resources),
            )
        )
        statements.append(
            _statement(
                "ReadHarnessOauthCredentialSecret",
                ("secretsmanager:GetSecretValue",),
                oauth_secret_arns,
            )
        )
    if network_mode == "PUBLIC" and pull_public_managed_image:
        statements.append(
            _statement(
                "PullHarnessManagedPublicImage",
                ("ecr-public:GetAuthorizationToken", "sts:GetServiceBearerToken"),
                ("*",),
            )
        )
    if managed_vpc_ecr_repository_arns:
        statements.extend(
            (
                _statement(
                    "PullHarnessManagedVpcImage",
                    (
                        "ecr:BatchCheckLayerAvailability",
                        "ecr:BatchGetImage",
                        "ecr:GetDownloadUrlForLayer",
                    ),
                    managed_vpc_ecr_repository_arns,
                ),
                _statement(
                    "GetHarnessEcrAuthorization",
                    ("ecr:GetAuthorizationToken",),
                    ("*",),
                ),
            )
        )
    if custom_ecr_repository_arns:
        statements.append(
            _statement(
                "PullHarnessCustomPrivateImage",
                ("ecr:BatchGetImage", "ecr:GetDownloadUrlForLayer"),
                custom_ecr_repository_arns,
            )
        )
        if not managed_vpc_ecr_repository_arns:
            statements.append(
                _statement(
                    "GetHarnessEcrAuthorization",
                    ("ecr:GetAuthorizationToken",),
                    ("*",),
                )
            )

    return RoleSpec(
        name=role_name,
        assumed_by="bedrock-agentcore.amazonaws.com",
        description="Execution role for one bounded Amazon Bedrock AgentCore Harness.",
        source_arn_patterns=harness_source_arn_patterns,
        policy_statements=tuple(statements),
        tags=(("agentic:owner", "agentcore-harness"),),
    )


def agentcore_harness_caller_requirements(
    *,
    harness_arn: str,
    execution_role_arn: str,
    endpoint_arns: tuple[str, ...] = (),
    memory_arns: tuple[str, ...] = (),
    include_managed_memory: bool = False,
    creation_tag_resource_patterns: tuple[str, ...] = (),
    include_resource_tagging: bool = True,
) -> AgentCoreHarnessCallerRequirements:
    """Return exact deploy/invoke permissions for one Harness and its endpoints."""

    if not harness_arn.startswith("arn:") or ":harness/" not in harness_arn:
        raise ValueError("harness_arn must be an AgentCore Harness ARN")
    if not execution_role_arn.startswith("arn:aws") or ":role/" not in execution_role_arn:
        raise ValueError("execution_role_arn must be an IAM role ARN")
    if any("/harness-endpoint/" not in value for value in endpoint_arns):
        raise ValueError("endpoint_arns must be AgentCore Harness endpoint ARNs")
    if any(":memory/" not in value for value in memory_arns):
        raise ValueError("memory_arns must be AgentCore Memory ARNs")
    if any(not value.startswith("arn:") for value in creation_tag_resource_patterns):
        raise ValueError("creation_tag_resource_patterns must be bounded ARNs")
    if include_managed_memory and not memory_arns:
        raise ValueError("managed Harness memory requires bounded Memory ARNs")
    create_actions = [
        "bedrock-agentcore:CreateAgentRuntime",
        "bedrock-agentcore:CreateHarness",
    ]
    harness_actions = [
        "bedrock-agentcore:UpdateAgentRuntime",
        "bedrock-agentcore:UpdateHarness",
        "bedrock-agentcore:DeleteAgentRuntime",
        "bedrock-agentcore:DeleteHarness",
    ]
    if include_managed_memory:
        create_actions.append("bedrock-agentcore:CreateMemory")

    invocation_resources = (harness_arn, *endpoint_arns)
    statements: list[Mapping[str, Any]] = [
        _statement(
            "CreateHarnessAndUnderlyingRuntime",
            tuple(create_actions),
            ("*",),
        ),
        _statement(
            "ManageHarnessAndUnderlyingRuntime",
            tuple(
                [
                    *harness_actions,
                    "bedrock-agentcore:GetHarness",
                    "bedrock-agentcore:ListHarnessVersions",
                ]
            ),
            (harness_arn,),
        ),
        _statement(
            "ListHarnesses",
            ("bedrock-agentcore:ListHarnesses",),
            ("*",),
        ),
        _statement(
            "CreateHarnessEndpoint",
            (
                "bedrock-agentcore:CreateAgentRuntimeEndpoint",
                "bedrock-agentcore:CreateHarnessEndpoint",
            ),
            (harness_arn,),
        ),
        _statement(
            "ManageHarnessEndpoints",
            (
                "bedrock-agentcore:DeleteAgentRuntimeEndpoint",
                "bedrock-agentcore:DeleteHarnessEndpoint",
                "bedrock-agentcore:GetHarnessEndpoint",
                "bedrock-agentcore:UpdateAgentRuntimeEndpoint",
                "bedrock-agentcore:UpdateHarnessEndpoint",
            ),
            invocation_resources,
        ),
        _statement(
            "ListHarnessEndpoints",
            ("bedrock-agentcore:ListHarnessEndpoints",),
            (harness_arn,),
        ),
        _statement(
            "InvokeHarnessAndUnderlyingRuntime",
            (
                "bedrock-agentcore:InvokeAgentRuntime",
                "bedrock-agentcore:InvokeHarness",
            ),
            invocation_resources,
        ),
        _statement(
            "PassHarnessExecutionRole",
            ("iam:PassRole",),
            (execution_role_arn,),
            condition={"StringEquals": {"iam:PassedToService": "bedrock-agentcore.amazonaws.com"}},
        ),
    ]
    if memory_arns:
        memory_actions = ["bedrock-agentcore:GetMemory"]
        if include_managed_memory:
            memory_actions.extend(
                ("bedrock-agentcore:UpdateMemory", "bedrock-agentcore:DeleteMemory")
            )
        statements.append(
            _statement(
                "ManageConfiguredHarnessMemory",
                tuple(memory_actions),
                memory_arns,
            )
        )
    if include_resource_tagging:
        statements.append(
            _statement(
                "TagAdoptedHarnessResources",
                (
                    "bedrock-agentcore:TagResource",
                    "bedrock-agentcore:UntagResource",
                ),
                (harness_arn, *endpoint_arns, *memory_arns),
            )
        )
    if creation_tag_resource_patterns:
        statements.append(
            _statement(
                "TagHarnessResourcesDuringCreate",
                ("bedrock-agentcore:TagResource",),
                creation_tag_resource_patterns,
            )
        )
    return AgentCoreHarnessCallerRequirements(statements=tuple(statements))


def agentcore_runtime_network_guardrails(
    *,
    approved_subnet_ids: tuple[str, ...],
    approved_security_group_ids: tuple[str, ...],
) -> tuple[Mapping[str, Any], ...]:
    """Deny underlying Runtime create/update outside approved VPC resources.

    Current AgentCore VPC condition keys are defined on Runtime create/update,
    not directly on the Harness APIs. Deployment profiles must attach these
    guardrails to the principal that creates or updates Harnesses.
    """

    if not approved_subnet_ids or not approved_security_group_ids:
        raise ValueError("AgentCore VPC guardrails require subnets and security groups")
    actions = (
        "bedrock-agentcore:CreateAgentRuntime",
        "bedrock-agentcore:UpdateAgentRuntime",
    )
    return (
        deep_freeze_json(
            {
                "Sid": "DenyHarnessRuntimeWithoutVpc",
                "Effect": "Deny",
                "Action": list(actions),
                "Resource": "*",
                "Condition": {
                    "Null": {
                        "bedrock-agentcore:subnets": "true",
                        "bedrock-agentcore:securityGroups": "true",
                    }
                },
            }
        ),
        deep_freeze_json(
            {
                "Sid": "DenyHarnessRuntimeOutsideApprovedVpc",
                "Effect": "Deny",
                "Action": list(actions),
                "Resource": "*",
                "Condition": {
                    "ForAnyValue:StringNotEquals": {
                        "bedrock-agentcore:subnets": list(approved_subnet_ids),
                        "bedrock-agentcore:securityGroups": list(approved_security_group_ids),
                    }
                },
            }
        ),
    )


__all__ = [
    "AGENTCORE_HARNESS_CLOUDTRAIL_RESOURCE_TYPE",
    "AgentCoreHarnessCallerRequirements",
    "agentcore_harness_caller_requirements",
    "agentcore_harness_execution_role",
    "agentcore_runtime_network_guardrails",
]
