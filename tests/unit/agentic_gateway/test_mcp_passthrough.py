"""Native-envelope regressions: HTTP empty output is not MCP passthrough."""

from __future__ import annotations

import copy
from types import SimpleNamespace

import pytest

from agentic_harness.control_plane.gateway.integrations import (
    compose_request_interceptors,
    compose_response_interceptors,
    is_passthrough_result,
)
from agentic_harness.governance.finops.integrations.gateway import (
    build_response_interceptor,
    parse_request,
    passthrough,
)
from agentic_harness.shared.gateway_interceptors import gateway_passthrough
from agentic_harness.shared.identity.integrations.gateway.interceptor import (
    passthrough as identity_request_passthrough,
)
from agentic_harness.shared.identity.integrations.gateway.interceptor import (
    response_passthrough as identity_response_passthrough,
)


def native_event(method="tools/call", *, error=False, status=200):
    request = {
        "jsonrpc": "2.0", "id": "rpc-exact", "method": method,
        "params": {"name": "service___read", "arguments": {"value": "unaltered"}},
    }
    if method == "notifications/initialized":
        request = {"jsonrpc": "2.0", "method": method}
    result = (
        {"error": {"code": -32000, "message": "provider error", "data": {"reason": "exact"}}}
        if error else
        {"result": {"content": [{"type": "text", "text": '{"native":"receipt"}'}],
                    "structuredContent": {"native": "receipt"}, "isError": False}}
    )
    body = {"jsonrpc": "2.0", "id": "rpc-exact", **result}
    return {
        "interceptorInputVersion": "1.0",
        "mcp": {
            "rawGatewayRequest": {"body": "original raw request"},
            "gatewayRequest": {"path": "/mcp", "httpMethod": "POST",
                               "headers": {"Authorization": "private-not-output"}, "body": request},
            "gatewayResponse": {"statusCode": status, "headers": {"Mcp-Session-Id": "native"},
                                "body": body},
        },
    }


@pytest.mark.parametrize("method", [
    "tools/call", "tools/list", "initialize", "ping", "notifications/initialized",
])
def test_request_exact_native_body_and_no_auth_header_projection(method):
    event = native_event(method)
    original = copy.deepcopy(event)
    expected = {"interceptorOutputVersion": "1.0", "mcp": {
        "transformedGatewayRequest": {"body": event["mcp"]["gatewayRequest"]["body"]}}}
    assert identity_request_passthrough(event) == expected
    assert passthrough("mcp", event=event) == expected
    assert event == original
    # Returning the body must not make later transforms mutate the admitted input.
    released = identity_request_passthrough(event)
    released["mcp"]["transformedGatewayRequest"]["body"]["method"] = "changed"
    assert event == original


@pytest.mark.parametrize(("error", "status"), [(False, 200), (True, 200), (True, 403), (True, 503)])
def test_response_exact_native_jsonrpc_error_or_success_and_http_status(error, status):
    event = native_event(error=error, status=status)
    expected = {"interceptorOutputVersion": "1.0", "mcp": {"transformedGatewayResponse": {
        "body": event["mcp"]["gatewayResponse"]["body"], "statusCode": status}}}
    assert identity_response_passthrough(event) == expected
    assert passthrough("mcp", event=event, response=True) == expected
    assert identity_response_passthrough(event) == expected  # native interceptor replay


@pytest.mark.parametrize("body", [None, "", {}])
def test_notification_empty_body_is_preserved_without_inventing_jsonrpc(body):
    event = native_event("notifications/initialized", status=202)
    event["mcp"]["gatewayResponse"]["body"] = body
    released = gateway_passthrough(event, response=True)
    assert released["mcp"]["transformedGatewayResponse"] == {"statusCode": 202, "body": body}
    assert "transformedGatewayRequest" not in released["mcp"]


@pytest.mark.parametrize("response", [False, True])
def test_http_buffered_and_filtered_body_still_uses_documented_empty_transform(response):
    event = {"http": {"gatewayRequest": None, "gatewayResponse": {
        "body": None, "statusCode": 200, "contentType": "application/json"}}}
    assert gateway_passthrough(event, response=response) == {
        "interceptorOutputVersion": "1.0", "http": {}}
    assert passthrough("http") == {"interceptorOutputVersion": "1.0", "http": {}}


@pytest.mark.parametrize("mutation", [
    lambda e: e["mcp"].pop("gatewayRequest"),
    lambda e: e["mcp"].update(gatewayRequest=None),
    lambda e: e["mcp"]["gatewayRequest"].pop("body"),
    lambda e: e["mcp"]["gatewayRequest"].update(body=None),
    lambda e: e["mcp"]["gatewayRequest"].update(body='{"jsonrpc":"2.0"}'),
])
def test_missing_or_unparsed_native_request_rejected_before_admission(mutation):
    event = native_event()
    mutation(event)
    with pytest.raises(ValueError):
        parse_request(event, SimpleNamespace(aws_request_id="lambda-request"))
    with pytest.raises(ValueError):
        identity_request_passthrough(event)


@pytest.mark.parametrize("mutation", [
    lambda e: e["mcp"].pop("gatewayResponse"),
    lambda e: e["mcp"].update(gatewayResponse=None),
    lambda e: e["mcp"]["gatewayResponse"].pop("body"),
    lambda e: e["mcp"]["gatewayResponse"].update(body=[]),
    lambda e: e["mcp"]["gatewayResponse"].update(statusCode=True),
    lambda e: e["mcp"]["gatewayResponse"].update(statusCode=0),
])
def test_missing_response_or_invalid_status_never_becomes_empty_success(mutation):
    event = native_event()
    mutation(event)
    with pytest.raises(ValueError):
        identity_response_passthrough(event)
    with pytest.raises(ValueError):
        build_response_interceptor(SimpleNamespace(response=lambda *_: (_ for _ in ()).throw(
            RuntimeError("settlement unavailable"))))(event)


def test_financial_settlement_exception_preserves_actual_provider_response():
    event = native_event()
    def broken(*_):
        raise RuntimeError("financial store unavailable")
    output = build_response_interceptor(SimpleNamespace(response=broken))(event)
    assert output["mcp"]["transformedGatewayResponse"]["body"] == event["mcp"]["gatewayResponse"]["body"]
    assert output["mcp"]["transformedGatewayResponse"]["statusCode"] == 200


def test_public_mcp_passthrough_without_native_input_cannot_manufacture_success():
    with pytest.raises(ValueError, match="original native event"):
        passthrough("mcp")


def test_ambiguous_protocol_envelope_cannot_be_treated_as_http_passthrough():
    event = native_event()
    event["http"] = {}
    with pytest.raises(ValueError, match="unsupported"):
        gateway_passthrough(event)


def test_jsonrpc_boolean_identifier_is_not_equal_to_numeric_identifier():
    event = native_event()
    event["mcp"]["gatewayResponse"]["body"]["id"] = 1
    changed = gateway_passthrough(event, response=True)
    changed["mcp"]["transformedGatewayResponse"]["body"]["id"] = True
    assert not is_passthrough_result(changed, protocol="mcp", event=event, response=True)


def test_request_denial_is_not_replaced_by_validation_of_missing_original_body():
    event = native_event()
    event["mcp"]["gatewayRequest"].pop("body")
    deny = {"interceptorOutputVersion": "1.0", "mcp": {"transformedGatewayResponse": {
        "statusCode": 403, "body": {"jsonrpc": "2.0", "id": None, "error": {"code": -32001}}}}}
    assert compose_request_interceptors(lambda *_: deny)(event) == deny


def test_request_composition_carries_rewrite_after_explicit_identity_passthrough():
    event = native_event()
    observed = []
    def route(current, _context):
        body = copy.deepcopy(current["mcp"]["gatewayRequest"]["body"])
        body["params"]["name"] = "selected___read"
        return {"interceptorOutputVersion": "1.0", "mcp": {
            "transformedGatewayRequest": {"body": body}}}
    def admit(current, _context):
        observed.append(current["mcp"]["gatewayRequest"]["body"])
        return passthrough("mcp", event=current)
    output = compose_request_interceptors(
        lambda e, _: identity_request_passthrough(e), route, admit)(event)
    assert observed[0]["params"]["name"] == "selected___read"
    assert output["mcp"]["transformedGatewayRequest"]["body"] == observed[0]
    assert event["mcp"]["gatewayRequest"]["body"]["params"]["name"] == "service___read"


def test_response_unchanged_allow_never_masks_later_denial_and_settlement_runs():
    event = native_event()
    calls = []
    def deny(_event, _context):
        calls.append("deny")
        return {"interceptorOutputVersion": "1.0", "mcp": {
            "transformedGatewayResponse": {"statusCode": 403, "body": {
                "jsonrpc": "2.0", "id": "rpc-exact", "error": {"code": -32001}}}}}
    def settle(current, _context):
        calls.append("settle")
        return passthrough("mcp", event=current, response=True)
    result = compose_response_interceptors(
        lambda e, _: identity_response_passthrough(e), deny, settle)(event)
    assert result["mcp"]["transformedGatewayResponse"]["statusCode"] == 403
    assert calls == ["deny", "settle"]


def test_response_unchanged_allow_never_masks_catalogue_filter():
    event = native_event("tools/list")
    event["mcp"]["gatewayResponse"]["body"]["result"] = {
        "tools": [{"name": "allowed"}, {"name": "foreign"}]}
    def filter_tools(current, _context):
        result = gateway_passthrough(current, response=True)
        result["mcp"]["transformedGatewayResponse"]["body"]["result"]["tools"] = [{"name": "allowed"}]
        return result
    output = compose_response_interceptors(
        lambda e, _: identity_response_passthrough(e), filter_tools)(event)
    assert output["mcp"]["transformedGatewayResponse"]["body"]["result"]["tools"] == [{"name": "allowed"}]
    assert len(event["mcp"]["gatewayResponse"]["body"]["result"]["tools"]) == 2


def test_legacy_internal_empty_markers_are_normalized_at_final_mcp_wire_boundary():
    event = native_event()
    def legacy(_event, _context):
        return {"interceptorOutputVersion": "1.0", "mcp": {}}
    assert compose_response_interceptors(legacy)(event) == gateway_passthrough(event, response=True)
    assert compose_request_interceptors(legacy)(event) == gateway_passthrough(event)
