from __future__ import annotations

import boto3
import pytest
from botocore.exceptions import ClientError
from botocore.validate import ParamValidator

from agentic_harness.execution.runtime.agentcore import (
    AgentCoreRuntimeInvoker,
    McpInvocation,
    RuntimeAuthorizationError,
    RuntimeInvocation,
    RuntimeProtocol,
    RuntimeRef,
    RuntimeResponseTooLargeError,
    RuntimeSession,
    RuntimeThrottledError,
    TraceContext,
)
from agentic_harness.execution.runtime.agentcore.testing import (
    FakeAgentCoreDataClient,
    FakeStreamingBody,
)
from agentic_harness.shared.config import AwsEnvironment


def _runtime() -> RuntimeRef:
    return RuntimeRef(
        identifier="arn:aws:bedrock-agentcore:us-east-1:123456789012:runtime/example",
        qualifier="prod",
    )


def test_invoker_emits_exact_shape_merges_trace_and_closes_body() -> None:
    body = FakeStreamingBody(b'{"ok":true}')
    client = FakeAgentCoreDataClient(
        [
            {
                "contentType": "application/json",
                "response": body,
                "statusCode": 200,
                "runtimeSessionId": "session-" + "s" * 40,
                "ResponseMetadata": {"RequestId": "request-1"},
            }
        ]
    )
    invoker = AgentCoreRuntimeInvoker(
        client=client,
        propagation_injector=lambda: {
            "traceparent": "00-" + "1" * 32 + "-" + "2" * 16 + "-01",
            "baggage": "application_job_id=job-1",
        },
    )
    response = invoker.invoke(
        RuntimeInvocation(
            runtime=_runtime(),
            protocol=RuntimeProtocol.MCP,
            payload={"b": 2, "a": 1},
            session=RuntimeSession(
                session_id="session-" + "s" * 40,
                user_id="user-ref",
                mcp_session_id="mcp-1",
            ),
            mcp=McpInvocation(protocol_version="2025-03-26", method="tools/call", name="tool"),
            trace=TraceContext(trace_id="Root=1-test"),
        )
    )

    request = client.invocations[0]
    assert request == {
        "agentRuntimeArn": _runtime().identifier,
        "payload": b'{"a":1,"b":2}',
        "contentType": "application/json",
        "accept": "application/json",
        "qualifier": "prod",
        "runtimeSessionId": "session-" + "s" * 40,
        "runtimeUserId": "user-ref",
        "mcpSessionId": "mcp-1",
        "mcpProtocolVersion": "2025-03-26",
        "mcpMethod": "tools/call",
        "mcpName": "tool",
        "traceId": "Root=1-test",
        "traceParent": "00-" + "1" * 32 + "-" + "2" * 16 + "-01",
        "baggage": "application_job_id=job-1",
    }
    assert response.json() == {"ok": True}
    assert response.request_id == "request-1"
    assert body.closed is True

    service = boto3.Session(region_name="us-east-1")._session.get_service_model("bedrock-agentcore")
    shape = service.operation_model("InvokeAgentRuntime").input_shape
    report = ParamValidator().validate(request, shape)
    assert report.has_errors() is False, report.generate_report()


def test_oversize_response_is_closed() -> None:
    body = FakeStreamingBody(b"12345")
    client = FakeAgentCoreDataClient(
        [{"contentType": "text/plain", "response": body, "statusCode": 200}]
    )
    invoker = AgentCoreRuntimeInvoker(client=client, max_response_bytes=4)
    with pytest.raises(RuntimeResponseTooLargeError):
        invoker.invoke(RuntimeInvocation(runtime=_runtime(), payload=b"request"))
    assert body.closed is True


@pytest.mark.parametrize(
    ("code", "status", "expected"),
    [
        ("AccessDeniedException", 403, RuntimeAuthorizationError),
        ("ThrottlingException", 429, RuntimeThrottledError),
    ],
)
def test_client_errors_are_sanitized_and_typed(code, status, expected) -> None:
    error = ClientError(
        {
            "Error": {"Code": code, "Message": "sensitive provider detail"},
            "ResponseMetadata": {"HTTPStatusCode": status, "RequestId": "request-2"},
        },
        "InvokeAgentRuntime",
    )
    invoker = AgentCoreRuntimeInvoker(client=FakeAgentCoreDataClient(error=error))
    with pytest.raises(expected) as raised:
        invoker.invoke(RuntimeInvocation(runtime=_runtime(), payload={"message": "hello"}))
    assert "sensitive provider detail" not in str(raised.value)
    assert raised.value.request_id == "request-2"


def test_client_factory_is_lazy_and_reused() -> None:
    calls = []

    def factory():
        calls.append("create")
        return FakeAgentCoreDataClient(
            [
                {"contentType": "text/plain", "response": b"one"},
                {"contentType": "text/plain", "response": b"two"},
            ]
        )

    invoker = AgentCoreRuntimeInvoker(client_factory=factory)
    assert calls == []
    invoker.invoke(RuntimeInvocation(runtime=_runtime(), payload="one"))
    invoker.invoke(RuntimeInvocation(runtime=_runtime(), payload="two"))
    assert calls == ["create"]


def test_invoker_accepts_shared_aws_environment() -> None:
    environment = AwsEnvironment(
        region="eu-central-1",
        endpoint_url="https://agentcore.internal",
    )
    invoker = AgentCoreRuntimeInvoker(region_name=environment)

    assert invoker._client_kwargs == {
        "region_name": "eu-central-1",
        "endpoint_url": "https://agentcore.internal",
    }
