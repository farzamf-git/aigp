"""Offline assertions for AWS API shapes relied on by the HITL adapters."""

from importlib.metadata import version

from botocore.session import Session
from packaging.version import Version


def _operation(service: str, operation: str):
    return Session().get_service_model(service).operation_model(operation)


def test_pinned_agentcore_and_botocore_models_are_current_enough():
    assert Version(version("bedrock-agentcore")) >= Version("1.24.0")
    assert Version(version("bedrock-agentcore-starter-toolkit")) >= Version("0.3.13")
    assert Version(version("boto3")) >= Version("1.43.99")
    assert Version(version("botocore")) >= Version("1.43.99")


def test_dynamodb_transaction_shape_supports_idempotent_atomic_decisions():
    members = _operation("dynamodb", "TransactWriteItems").input_shape.members

    assert {"TransactItems", "ClientRequestToken"} <= members.keys()


def test_step_functions_callback_shapes_match_the_resume_port():
    expected = {
        "SendTaskSuccess": {"taskToken", "output"},
        "SendTaskFailure": {"taskToken", "error", "cause"},
        "SendTaskHeartbeat": {"taskToken"},
    }

    for operation, members in expected.items():
        assert members <= _operation("stepfunctions", operation).input_shape.members.keys()


def test_api_gateway_and_agentcore_shapes_used_by_composition_are_present():
    api_gateway = _operation("apigateway", "PutIntegration").input_shape.members
    runtime = _operation("bedrock-agentcore", "InvokeAgentRuntime").input_shape.members
    control = Session().get_service_model("bedrock-agentcore-control")

    assert "responseTransferMode" in api_gateway
    assert {"agentRuntimeArn", "payload", "runtimeSessionId"} <= runtime.keys()
    assert {
        "CreateAgentRuntime",
        "CreateGateway",
        "CreateGatewayRateLimit",
        "CreateHarness",
        "CreatePolicyEngine",
        "CreateWorkloadIdentity",
    } <= set(control.operation_names)

    create_harness = control.operation_model("CreateHarness").input_shape
    tools = create_harness.members["tools"].member
    tool_config = tools.members["config"]

    assert "inlineFunction" in tool_config.members
    assert {"description", "inputSchema"} <= tool_config.members["inlineFunction"].members.keys()
