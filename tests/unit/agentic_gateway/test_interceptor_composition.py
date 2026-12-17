from __future__ import annotations

import pytest

from agentic_harness.control_plane.gateway.integrations import (
    compose_request_interceptors,
    compose_response_interceptors,
    is_passthrough_result,
)


def _event() -> dict:
    return {"requestId": "request-1", "http": {"gatewayRequest": {}}}


def _passthrough(_event, _context=None) -> dict:
    return {"interceptorOutputVersion": "1.0", "http": {}}


def _deny(_event, _context=None) -> dict:
    return {
        "interceptorOutputVersion": "1.0",
        "http": {"transformedGatewayResponse": {"statusCode": 403}},
    }


def test_request_chain_stops_before_reserving_control_after_denial() -> None:
    calls: list[str] = []

    def authorize(event, context=None):
        del event, context
        calls.append("identity")
        return _deny(None)

    def reserve(event, context=None):
        del event, context
        calls.append("finops")
        return _passthrough(None)

    result = compose_request_interceptors(authorize, reserve)(_event())

    assert result["http"]["transformedGatewayResponse"]["statusCode"] == 403
    assert calls == ["identity"]


def test_request_chain_carries_governed_route_into_finops_admission() -> None:
    observed_models: list[str] = []

    def route(event, context=None):
        del context
        request = dict(event["http"]["gatewayRequest"])
        request["body"] = "selected-model"
        return {
            "interceptorOutputVersion": "1.0",
            "http": {"transformedGatewayRequest": request},
        }

    def reserve(event, context=None):
        del context
        observed_models.append(event["http"]["gatewayRequest"]["body"])
        return _passthrough(event)

    result = compose_request_interceptors(route, reserve)(_event())

    assert observed_models == ["selected-model"]
    assert result["http"]["transformedGatewayRequest"]["body"] == "selected-model"


def test_response_chain_runs_settlement_after_identity_denial() -> None:
    calls: list[str] = []

    def authorize(event, context=None):
        del event, context
        calls.append("identity")
        return _deny(None)

    def settle(event, context=None):
        del event, context
        calls.append("finops")
        return _passthrough(None)

    result = compose_response_interceptors(authorize, settle)(_event())

    assert result["http"]["transformedGatewayResponse"]["statusCode"] == 403
    assert calls == ["identity", "finops"]


def test_response_chain_runs_later_cleanup_before_reraising() -> None:
    calls: list[str] = []

    def broken(event, context=None):
        del event, context
        calls.append("broken")
        raise RuntimeError("identity unavailable")

    def settle(event, context=None):
        del event, context
        calls.append("finops")
        return _passthrough(None)

    with pytest.raises(RuntimeError, match="identity unavailable"):
        compose_response_interceptors(broken, settle)(_event())

    assert calls == ["broken", "finops"]


def test_result_validation_rejects_wrong_protocol_envelope() -> None:
    with pytest.raises(ValueError, match="no 'http' envelope"):
        is_passthrough_result(
            {"interceptorOutputVersion": "1.0", "mcp": {}},
            protocol="http",
        )
