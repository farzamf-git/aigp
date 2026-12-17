"""Current-GA IAM contracts for Amazon Bedrock AgentCore Harness."""

import pytest
from botocore.session import Session

from agentic_harness_delivery.iam import (
    AGENTCORE_HARNESS_CLOUDTRAIL_RESOURCE_TYPE,
    agentcore_harness_caller_requirements,
    agentcore_harness_execution_role,
    agentcore_runtime_network_guardrails,
    trust_policy,
)


def _actions(statements) -> set[str]:
    return {action for statement in statements for action in statement.get("Action", ())}


def test_execution_role_has_exact_trust_model_gateway_identity_and_vpc_image_access() -> None:
    role = agentcore_harness_execution_role(
        role_name="support-harness",
        harness_source_arn_patterns=(
            "arn:aws:bedrock-agentcore:us-west-2:{account_id}:harness/support-*",
        ),
        model_arns=("arn:aws:bedrock:us-west-2:123456789012:inference-profile/support",),
        runtime_log_group_arns=(
            "arn:aws:logs:us-west-2:123456789012:"
            "log-group:/aws/bedrock-agentcore/runtimes/support-*",
        ),
        runtime_log_stream_arns=(
            "arn:aws:logs:us-west-2:123456789012:"
            "log-group:/aws/bedrock-agentcore/runtimes/support-*:log-stream:*",
        ),
        memory_arns=("arn:aws:bedrock-agentcore:us-west-2:123456789012:memory/support-*",),
        gateway_arns=("arn:aws:bedrock-agentcore:us-west-2:123456789012:gateway/support-*",),
        workload_identity_resources=(
            "arn:aws:bedrock-agentcore:us-west-2:123456789012:workload-identity-directory/default",
            "arn:aws:bedrock-agentcore:us-west-2:123456789012:"
            "workload-identity-directory/default/workload-identity/support-*",
        ),
        oauth_credential_resources=(
            "arn:aws:bedrock-agentcore:us-west-2:123456789012:token-vault/default",
            "arn:aws:bedrock-agentcore:us-west-2:123456789012:"
            "token-vault/default/oauth2credentialprovider/provider-a",
        ),
        oauth_secret_arns=(
            "arn:aws:secretsmanager:us-west-2:123456789012:"
            "secret:bedrock-agentcore-identity!default/oauth2/provider-a-*",
        ),
        managed_vpc_ecr_repository_arns=("arn:aws:ecr:us-west-2:*:repository/harness-*",),
        custom_ecr_repository_arns=(
            "arn:aws:ecr:us-west-2:123456789012:repository/support-custom",
        ),
        network_mode="VPC",
        jwt_user_propagation=True,
    )

    trust = trust_policy(
        role.assumed_by,
        source_account="123456789012",
        source_arn_patterns=role.source_arn_patterns,
    )
    condition = trust["Statement"][0]["Condition"]
    actions = _actions(role.policy_statements)

    assert condition["StringEquals"]["aws:SourceAccount"] == "123456789012"
    assert condition["ArnLike"]["aws:SourceArn"] == [
        "arn:aws:bedrock-agentcore:us-west-2:123456789012:harness/support-*"
    ]
    assert "bedrock:InvokeModel" in actions
    assert "bedrock-agentcore:InvokeGateway" in actions
    assert "bedrock-agentcore:GetResourceOauth2Token" in actions
    assert "bedrock-agentcore:GetWorkloadAccessTokenForJWT" in actions
    assert "bedrock-agentcore:CreateEvent" in actions
    assert "secretsmanager:GetSecretValue" in actions
    assert "bedrock-agentcore:GetWorkloadAccessTokenForUserId" not in actions
    assert "ecr:GetAuthorizationToken" in actions
    assert "ecr:BatchCheckLayerAvailability" in actions
    assert {
        "bedrock-agentcore:CreateEvent",
        "bedrock-agentcore:DeleteEvent",
        "bedrock-agentcore:GetEvent",
        "bedrock-agentcore:ListEvents",
        "bedrock-agentcore:RetrieveMemoryRecords",
    } <= actions
    assert "bedrock-agentcore:BatchCreateMemoryRecords" not in actions
    assert "bedrock-agentcore:GetMemoryRecord" not in actions


def test_caller_requirements_pair_harness_runtime_endpoint_memory_and_passrole() -> None:
    harness = "arn:aws:bedrock-agentcore:us-west-2:123456789012:harness/support-UuFdkQoXSL"
    endpoint = f"{harness}/harness-endpoint/production"
    memory = "arn:aws:bedrock-agentcore:us-west-2:123456789012:memory/harness_support_*"
    requirements = agentcore_harness_caller_requirements(
        harness_arn=harness,
        endpoint_arns=(endpoint,),
        memory_arns=(memory,),
        include_managed_memory=True,
        creation_tag_resource_patterns=(
            "arn:aws:bedrock-agentcore:us-west-2:123456789012:harness/support-*",
            "arn:aws:bedrock-agentcore:us-west-2:123456789012:runtime/support-*",
            "arn:aws:bedrock-agentcore:us-west-2:123456789012:memory/support-*",
        ),
        execution_role_arn="arn:aws:iam::123456789012:role/support-harness",
    )
    actions = _actions(requirements.statements)

    assert {"bedrock-agentcore:InvokeHarness", "bedrock-agentcore:InvokeAgentRuntime"} <= actions
    assert {"bedrock-agentcore:CreateHarness", "bedrock-agentcore:CreateAgentRuntime"} <= actions
    assert {"bedrock-agentcore:CreateMemory", "bedrock-agentcore:UpdateMemory"} <= actions
    harness_statement = next(
        item
        for item in requirements.statements
        if item["Sid"] == "ManageHarnessAndUnderlyingRuntime"
    )
    assert harness_statement["Resource"] == (harness,)
    assert "bedrock-agentcore:UpdateMemory" not in harness_statement["Action"]
    memory_statement = next(
        item for item in requirements.statements if item["Sid"] == "ManageConfiguredHarnessMemory"
    )
    assert memory_statement["Action"] == (
        "bedrock-agentcore:GetMemory",
        "bedrock-agentcore:UpdateMemory",
        "bedrock-agentcore:DeleteMemory",
    )
    assert memory_statement["Resource"] == (memory,)
    tagging = next(
        item for item in requirements.statements if item["Sid"] == "TagAdoptedHarnessResources"
    )
    assert tagging["Action"] == (
        "bedrock-agentcore:TagResource",
        "bedrock-agentcore:UntagResource",
    )
    assert tagging["Resource"] == (harness, endpoint, memory)
    create_tagging = next(
        item for item in requirements.statements if item["Sid"] == "TagHarnessResourcesDuringCreate"
    )
    assert create_tagging["Action"] == ("bedrock-agentcore:TagResource",)
    assert all(resource.startswith("arn:") for resource in create_tagging["Resource"])
    create_endpoint = next(
        item for item in requirements.statements if item["Sid"] == "CreateHarnessEndpoint"
    )
    assert create_endpoint["Resource"] == (harness,)
    endpoint_statement = next(
        item for item in requirements.statements if item["Sid"] == "ManageHarnessEndpoints"
    )
    assert endpoint in endpoint_statement["Resource"]
    pass_role = next(
        item for item in requirements.statements if item["Sid"] == "PassHarnessExecutionRole"
    )
    assert pass_role["Condition"]["StringEquals"]["iam:PassedToService"] == (
        "bedrock-agentcore.amazonaws.com"
    )
    assert (
        requirements.cloudtrail_resource_type
        == AGENTCORE_HARNESS_CLOUDTRAIL_RESOURCE_TYPE
        == "AWS::BedrockAgentCore::Runtime"
    )


def test_customer_memory_requires_get_only_on_the_exact_memory_resource() -> None:
    harness = "arn:aws:bedrock-agentcore:us-west-2:123456789012:harness/support-UuFdkQoXSL"
    memory = "arn:aws:bedrock-agentcore:us-west-2:123456789012:memory/customer-support"

    requirements = agentcore_harness_caller_requirements(
        harness_arn=harness,
        execution_role_arn="arn:aws:iam::123456789012:role/support-harness",
        memory_arns=(memory,),
    )

    memory_statement = next(
        item for item in requirements.statements if item["Sid"] == "ManageConfiguredHarnessMemory"
    )
    assert memory_statement["Action"] == ("bedrock-agentcore:GetMemory",)
    assert memory_statement["Resource"] == (memory,)
    assert "bedrock-agentcore:CreateMemory" not in _actions(requirements.statements)


def test_managed_memory_requires_a_bounded_memory_arn() -> None:
    with pytest.raises(ValueError, match="bounded Memory ARNs"):
        agentcore_harness_caller_requirements(
            harness_arn=(
                "arn:aws:bedrock-agentcore:us-west-2:123456789012:harness/support-UuFdkQoXSL"
            ),
            execution_role_arn=("arn:aws:iam::123456789012:role/support-harness"),
            include_managed_memory=True,
        )


def test_vpc_guardrails_target_underlying_runtime_condition_keys() -> None:
    statements = agentcore_runtime_network_guardrails(
        approved_subnet_ids=("subnet-a", "subnet-b"),
        approved_security_group_ids=("sg-a",),
    )

    assert all(
        statement["Action"]
        == (
            "bedrock-agentcore:CreateAgentRuntime",
            "bedrock-agentcore:UpdateAgentRuntime",
        )
        for statement in statements
    )
    assert statements[0]["Condition"]["Null"] == {
        "bedrock-agentcore:subnets": "true",
        "bedrock-agentcore:securityGroups": "true",
    }
    with pytest.raises(TypeError):
        statements[0]["Condition"]["Null"]["bedrock-agentcore:subnets"] = "false"


def test_installed_botocore_exposes_ga_harness_control_and_data_plane_shapes() -> None:
    session = Session()
    control = session.get_service_model("bedrock-agentcore-control")
    data = session.get_service_model("bedrock-agentcore")

    create = control.operation_model("CreateHarness")
    invoke = data.operation_model("InvokeHarness")
    endpoint = control.operation_model("CreateHarnessEndpoint")

    assert {
        "authorizerConfiguration",
        "environment",
        "environmentArtifact",
        "executionRoleArn",
        "harnessName",
        "memory",
        "model",
        "tools",
    } <= create.input_shape.members.keys()
    assert {
        "harnessArn",
        "messages",
        "qualifier",
        "runtimeSessionId",
        "traceId",
    } <= invoke.input_shape.members.keys()
    assert {"endpointName", "harnessId", "targetVersion"} <= endpoint.input_shape.members.keys()
