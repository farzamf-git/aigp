"""Request-bound adversarial MCP checks through the public Gateway client."""

import json
from contextlib import contextmanager

import pytest

from agentic_harness.control_plane.gateway import (
    AgenticGatewayClient,
    GatewayProtocolError,
    GatewayTargetError,
)
from agentic_harness.control_plane.gateway.mcp import parse_mcp_response
from agentic_harness.control_plane.gateway.testing import StaticSigner
from agentic_harness.control_plane.gateway.transport.http import GatewayHttpResponse, HttpTransport


class Transport(HttpTransport):
    def __init__(self, mutate=lambda value: value, *, sse=False):
        super().__init__()
        self.requests = []
        self.mutate = mutate
        self.sse = sse

    def post(self, **kwargs):
        self.requests.append(kwargs)
        request = json.loads(kwargs["body"])
        result = (
            {"tools": [{"name": "example___read"}]}
            if request["method"] == "tools/list"
            else {"structuredContent": {"ok": True, "result": "observed"}}
        )
        rpc = self.mutate({"jsonrpc": "2.0", "id": request["id"], "result": result})
        text = json.dumps(rpc)
        if self.sse:
            notification = json.dumps({"jsonrpc": "2.0", "method": "notifications/progress"})
            text = f"event: message\ndata: {notification}\n\nid: event-2\ndata: {text}\n\n"
        return GatewayHttpResponse(
            status_code=200,
            headers={"content-type": "text/event-stream" if self.sse else "application/json"},
            text=text,
        )


class Telemetry:
    def __init__(self):
        self.statuses = []

    @contextmanager
    def operation(self, *args, **kwargs):
        yield

    def event(self, *args, **kwargs):
        pass

    def histogram(self, *args, **kwargs):
        pass

    def counter(self, definition, *, attributes):
        self.statuses.append(attributes["status"])


def client(transport, telemetry=None):
    return AgenticGatewayClient(
        "https://gateway.example/mcp",
        "us-east-1",
        transport=transport,
        signer=StaticSigner(),
        instrumentation=telemetry,
    )


def malformed(case):
    def mutate(rpc):
        if case == "array":
            return [rpc]
        if case == "missing-version":
            rpc.pop("jsonrpc")
        elif case == "wrong-version":
            rpc["jsonrpc"] = "1.0"
        elif case == "missing-id":
            rpc.pop("id")
        elif case == "null-id":
            rpc["id"] = None
        elif case == "wrong-id":
            rpc["id"] = "another-request"
        elif case == "numeric-id":
            rpc["id"] = 1
        elif case == "bool-id":
            rpc["id"] = True
        elif case == "neither":
            rpc.pop("result")
        elif case == "both":
            rpc["error"] = {"code": -32000, "message": "remote failure"}
        elif case == "null-result":
            rpc["result"] = None
        elif case == "array-result":
            rpc["result"] = []
        else:
            rpc.pop("result")
            rpc["error"] = {
                "null-error": None,
                "string-error": "failure",
                "float-code": {"code": -32000.0, "message": "failure"},
                "bool-code": {"code": True, "message": "failure"},
                "missing-code": {"message": "failure"},
                "missing-message": {"code": -32000},
                "nonstring-message": {"code": -32000, "message": {"secret": "do-not-emit"}},
            }[case]
        return rpc

    return mutate


@pytest.mark.parametrize(
    "case",
    [
        "array",
        "missing-version",
        "wrong-version",
        "missing-id",
        "null-id",
        "wrong-id",
        "numeric-id",
        "bool-id",
        "neither",
        "both",
        "null-result",
        "array-result",
        "null-error",
        "string-error",
        "float-code",
        "bool-code",
        "missing-code",
        "missing-message",
        "nonstring-message",
    ],
)
@pytest.mark.parametrize("operation", ["list", "call"])
@pytest.mark.parametrize("sse", [False, True])
def test_malformed_envelope_cannot_succeed_or_replay(case, operation, sse):
    transport = Transport(malformed(case), sse=sse)
    telemetry = Telemetry()
    gateway = client(transport, telemetry)
    with pytest.raises(GatewayProtocolError) as error:
        if operation == "list":
            gateway.list_tools()
        else:
            gateway.call_tool("example___write", {"opaque_ref": "value"})
    assert len(transport.requests) == 1
    assert telemetry.statuses == ["error"]
    assert "do-not-emit" not in str(error.value)


@pytest.mark.parametrize("operation", ["list", "call"])
@pytest.mark.parametrize("sse", [False, True])
def test_valid_correlated_json_and_sse_work_through_public_client(operation, sse):
    transport = Transport(sse=sse)
    gateway = client(transport)
    if operation == "list":
        assert gateway.list_tools() == ["example___read"]
    else:
        assert gateway.call_tool("example___read", {}) == {"ok": True, "result": "observed"}
    assert len(transport.requests) == 1
    assert isinstance(json.loads(transport.requests[0]["body"])["id"], str)


@pytest.mark.parametrize(
    "result",
    [
        {"ok": False},
        {"isError": True, "content": [{"type": "text", "text": "secret-remote-message"}]},
        {"structuredContent": {"ok": False, "error": "secret-remote-message"}},
        {"content": [{"type": "text", "text": '{"ok":false,"error":"secret-remote-message"}'}]},
    ],
)
def test_valid_tool_failure_stays_a_sanitized_target_error_inside_span(result):
    transport = Transport(lambda rpc: {**rpc, "result": result})
    telemetry = Telemetry()
    with pytest.raises(GatewayTargetError) as error:
        client(transport, telemetry).call_tool("example___write", {})
    assert "secret-remote-message" not in str(error.value)
    assert telemetry.statuses == ["error"]
    assert len(transport.requests) == 1


def test_valid_remote_rpc_error_is_distinct_from_malformed_envelope():
    transport = Transport(
        lambda rpc: {
            "jsonrpc": "2.0",
            "id": rpc["id"],
            "error": {
                "code": -32000,
                "message": "secret-remote-message",
                "data": {"arbitrary": True},
            },
        }
    )
    telemetry = Telemetry()
    with pytest.raises(GatewayTargetError) as error:
        client(transport, telemetry).list_tools()
    assert "secret-remote-message" not in str(error.value)
    assert telemetry.statuses == ["error"]
    assert len(transport.requests) == 1


def test_numeric_id_type_cannot_match_boolean_or_string():
    for response_id in (True, "1"):
        with pytest.raises(GatewayProtocolError):
            parse_mcp_response(
                "application/json",
                json.dumps({"jsonrpc": "2.0", "id": response_id, "result": {}}),
                expected_request_id=1,
            )


def test_multiline_sse_framing_and_trailing_progress_keep_exact_response():
    response = (
        ': keepalive\r\nevent: message\r\ndata: {"jsonrpc":"2.0",\r\n'
        'data: "id":"request","result":{"ok":true}}\r\n\r\n'
        'data: {"jsonrpc":"2.0","method":"notifications/progress","params":{}}\r\n\r\n'
    )
    assert parse_mcp_response("text/event-stream", response, expected_request_id="request")[
        "result"
    ] == {"ok": True}


@pytest.mark.parametrize(
    "response",
    [
        'data: {"jsonrpc":"2.0","method":"notifications/progress"}\n\n',
        'data: {"jsonrpc":"2.0","id":"request","result":{}}\n\n'
        'data: {"jsonrpc":"2.0","id":"other","result":{}}\n\n',
    ],
)
def test_notification_only_or_multiple_sse_responses_cannot_complete_call(response):
    with pytest.raises(GatewayProtocolError):
        parse_mcp_response("text/event-stream", response, expected_request_id="request")


@pytest.mark.parametrize(
    "payload",
    [
        '{"jsonrpc":"2.0","id":"wrong","id":"request","result":{}}',
        '{"jsonrpc":"2.0","id":"request","result":{"value":NaN}}',
        '{"jsonrpc":"2.0","id":"request","result":{"value":Infinity}}',
    ],
)
def test_ambiguous_and_non_json_payloads_are_rejected(payload):
    with pytest.raises(GatewayProtocolError, match="malformed MCP JSON"):
        parse_mcp_response("application/json", payload, expected_request_id="request")


def test_standalone_parser_retains_mcp_numeric_id_support():
    assert (
        parse_mcp_response(
            "application/json",
            '{"jsonrpc":"2.0","id":1.5,"result":{}}',
            expected_request_id=1.5,
        )["id"]
        == 1.5
    )


@pytest.mark.parametrize(
    "result",
    [
        {},
        {"tools": None},
        {"tools": {}},
        {"tools": ["name"]},
        {"tools": [{"name": ""}]},
    ],
)
def test_invalid_discovery_payload_cannot_report_empty_success(result):
    transport = Transport(lambda rpc: {**rpc, "result": result})
    with pytest.raises(GatewayProtocolError):
        client(transport).list_tools()
    assert len(transport.requests) == 1


def test_tool_error_marker_requires_native_boolean_type():
    transport = Transport(lambda rpc: {**rpc, "result": {"isError": "false"}})
    with pytest.raises(GatewayProtocolError):
        client(transport).call_tool("example___write", {})


@pytest.mark.parametrize("result", [{"structuredContent": None}, {"content": "invalid"}])
def test_tool_content_requires_native_container_shape(result):
    transport = Transport(lambda rpc: {**rpc, "result": result})
    with pytest.raises(GatewayProtocolError):
        client(transport).call_tool("example___write", {})
