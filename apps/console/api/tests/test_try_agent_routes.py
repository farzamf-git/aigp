"""BLD-3 Try the agent: hermetic route tests with a fake Gateway transport (no network)."""

from __future__ import annotations

import json
import uuid

import pytest
from fastapi import FastAPI, HTTPException
from fastapi.testclient import TestClient

from agentic_harness.control_plane.gateway.transport.http import HttpTransport
from agentic_harness.shared.identity import PrincipalIdentity, PrincipalType
from agentic_harness.shared.observability.integrations.opentelemetry.propagation import (
    valid_traceparent,
)
from aigp_console_api.auth import ConsolePrincipal, resolve_principal
from aigp_console_api.try_agent_routes import gateway_from_environment, try_agent_router

GATEWAY = ("https://aigp-np-gw.gateway.bedrock-agentcore.us-west-2.amazonaws.com/mcp", {"use-case:probe": "probe-kit"})
BODY = {"application_ref": "application:reference", "use_case_ref": "use-case:probe", "prompt": "hello"}
TOKEN = {"Authorization": "Bearer eyJhbGciOi.builder.sig"}
SAMPLE2 = {"use_case": {"id": "sample2", "use_case_ref": "use-case:sample2", "application_ref": "application:sample2",
                        "display_name": "Sample 2", "try_agent_target": "kit:dev/RuntimeTarget.Name",
                        "generator": "aigp-sample2-kit-v1", "kit": {"repository": "https://github.com/example-org/s2.git",
                                                                     "commit": "1" * 40, "path": "kit"}},
           "environments": ["np"], "grants": {"application": ["console-builder"], "environment": ["console-operator"]},
           "reason": "onboard sample2"}


class FakeResponse:
    def __init__(self, status_code, text, headers):
        self.status_code, self.text, self.headers = status_code, text, headers


class FakeGateway:
    def __init__(self, status=200, text='{"answer":"hi"}', fail=False):
        self.calls, self.status, self.text, self.fail = [], status, text, fail

    def post(self, url, content, headers, timeout):
        self.calls.append({"url": url, "body": json.loads(content), "headers": headers, "timeout": timeout})
        if self.fail:
            raise TimeoutError("read timeout")
        return FakeResponse(self.status, self.text, {"content-type": "application/json", "x-amzn-RequestId": "req-1"})


def client(fake, gateway=GATEWAY, actions=("build:test",), scopes=("application:reference",)):
    def authorize(principal, action, ref):
        if ref not in principal.scope_refs:
            raise HTTPException(403, "out of scope")
    app = FastAPI()
    app.include_router(try_agent_router(authorize, gateway=gateway, transport=HttpTransport(client=fake)))
    app.dependency_overrides[resolve_principal] = lambda: ConsolePrincipal(
        identity=PrincipalIdentity(principal_type=PrincipalType.HUMAN, subject_key="actor:builder",
                                   identity_provider="local"),
        actions=frozenset(actions), scope_refs=frozenset(scopes))
    return TestClient(app)


def test_the_first_governed_call_forwards_the_builders_token_to_the_gateway_runtime_target():
    fake = FakeGateway()
    response = client(fake).post("/v1/build/try-agent", json=BODY, headers=TOKEN)
    assert response.status_code == 200, response.text
    view, call = response.json(), fake.calls[0]
    assert view["answer"] == '{"answer":"hi"}' and view["request_id"] == "req-1"
    assert call["url"] == "https://aigp-np-gw.gateway.bedrock-agentcore.us-west-2.amazonaws.com/probe-kit/invocations"
    assert call["body"] == {"prompt": "hello"} and call["timeout"] == 60.0
    assert call["headers"]["Authorization"] == TOKEN["Authorization"]
    session = call["headers"]["x-amzn-bedrock-agentcore-policy-session-id"]
    assert uuid.UUID(session).version == 4 and view["session_id"] == session


def test_the_call_sends_the_session_in_all_three_places_and_a_new_traceparent(caplog):
    fake = FakeGateway()
    with caplog.at_level("INFO", logger="aigp_console_api.try_agent_routes"):
        assert client(fake).post("/v1/build/try-agent", json=BODY, headers=TOKEN).status_code == 200
    headers = fake.calls[0]["headers"]
    # The answer's own line: the same keys as the interceptor's join lines, never the answer text.
    (line,) = [record for record in caplog.records if record.getMessage() == "try-agent answer"]
    assert (getattr(line, "session.id"), line.trace_id, line.request_id) == (
        headers["x-amzn-bedrock-agentcore-policy-session-id"], headers["traceparent"].split("-")[1], "req-1")
    assert fake.text not in str(vars(line))
    session = headers["x-amzn-bedrock-agentcore-policy-session-id"]
    assert headers["X-Amzn-Bedrock-AgentCore-Runtime-Session-Id"] == session
    assert headers["X-Amzn-Bedrock-AgentCore-Runtime-Custom-Policy-Session-Id"] == session
    assert valid_traceparent(headers["traceparent"]) == headers["traceparent"]
    # The Execution interceptor sets these from the verified token, never the Console.
    assert not {"X-Amzn-Bedrock-AgentCore-Runtime-Custom-User-Id",
                "X-Amzn-Bedrock-AgentCore-Runtime-Custom-Client-Id"} & set(headers)


@pytest.mark.parametrize("status", [400, 401, 403, 424, 429, 500])
def test_gateway_errors_pass_through_unchanged(status):
    body = json.dumps({"error": {"code": status, "message": "from gateway"}})
    response = client(FakeGateway(status=status, text=body)).post("/v1/build/try-agent", json=BODY, headers=TOKEN)
    assert response.status_code == status and response.text == body


def test_unconfigured_unknown_unauthorized_tokenless_and_failed_calls_fail_closed():
    fake = FakeGateway()
    assert client(fake, gateway=None).post("/v1/build/try-agent", json=BODY, headers=TOKEN).status_code == 503
    assert client(fake, gateway=(GATEWAY[0], {"use-case:other": "x"})).post(
        "/v1/build/try-agent", json=BODY, headers=TOKEN).status_code == 404
    assert client(fake, actions=()).post("/v1/build/try-agent", json=BODY, headers=TOKEN).status_code == 403
    assert client(fake, scopes=()).post("/v1/build/try-agent", json=BODY, headers=TOKEN).status_code == 403
    assert client(fake).post("/v1/build/try-agent", json=BODY).status_code == 401
    assert client(fake).post("/v1/build/try-agent", json=BODY,
                             headers={"Authorization": "Basic abc"}).status_code == 401
    assert fake.calls == []
    assert client(FakeGateway(fail=True)).post("/v1/build/try-agent", json=BODY, headers=TOKEN).status_code == 502


def test_a_malformed_gateway_url_refuses_to_start():
    with pytest.raises(RuntimeError):
        gateway_from_environment({"AIGP_TRY_AGENT_GATEWAY_URL": "http://gw.example/mcp"}, targets={})


def test_a_partial_configuration_is_unconfigured():
    assert gateway_from_environment({}, targets={}) is None
    assert gateway_from_environment({"AIGP_TRY_AGENT_GATEWAY_URL": GATEWAY[0]}) is None
    assert gateway_from_environment({"AIGP_TRY_AGENT_GATEWAY_URL": GATEWAY[0]}, targets={"u": "t"}) == (GATEWAY[0], {"u": "t"})


def test_the_try_target_comes_from_the_approved_record_with_no_deploy():
    from aigp_console_api.state import ConsoleState
    from aigp_console_api.use_case_registry import RecordReader, UseCaseRecord

    state = ConsoleState()
    reader = RecordReader(state)
    fake = FakeGateway()
    body = {**BODY, "use_case_ref": "use-case:sample2"}
    assert client(fake, gateway=(GATEWAY[0], reader)).post("/v1/build/try-agent", json=body, headers=TOKEN).status_code == 404
    state.use_cases["sample2"] = UseCaseRecord.model_validate(
        {**SAMPLE2, "try_agent_target_name": "sample2-runtime", "version": 1, "status": "approved",
         "prepared_by": "a", "prepared_at": "2026-12-07T00:00:00Z", "approved_by": "b"})
    fresh = client(fake, gateway=(GATEWAY[0], RecordReader(state)))  # a new container, or the next 45 s read
    assert fresh.post("/v1/build/try-agent", json=body, headers=TOKEN).status_code == 200
    assert fake.calls[0]["url"].endswith("/sample2-runtime/invocations")


def test_a_forced_primary_failure_is_forwarded_under_the_demo_profile_with_one_audit_line(monkeypatch, caplog):
    monkeypatch.setenv("AIGP_HARDENING_MODE", "demo")
    fake = FakeGateway()
    with caplog.at_level("WARNING", logger="aigp_console_api.try_agent_routes"):
        response = client(fake).post("/v1/build/try-agent", json={**BODY, "fault": "primary_server_error"},
                                     headers=TOKEN)
    assert response.status_code == 200, response.text
    assert fake.calls[0]["body"] == {"prompt": "hello", "fault": "primary_server_error"}
    (line,) = [record for record in caplog.records if "forced model failure" in record.getMessage()]
    assert line.subject_key == "actor:builder" and line.session_id == response.json()["session_id"]


def test_a_forced_primary_failure_is_refused_under_the_production_profile(monkeypatch):
    monkeypatch.setenv("AIGP_HARDENING_MODE", "production")
    fake = FakeGateway()
    response = client(fake).post("/v1/build/try-agent", json={**BODY, "fault": "primary_server_error"}, headers=TOKEN)
    assert response.status_code == 403 and response.json()["detail"]["code"] == "FAULT_INJECTION_REFUSED"
    assert fake.calls == []  # nothing reaches the Gateway
    assert client(fake).post("/v1/build/try-agent", json={**BODY, "fault": "other"}, headers=TOKEN).status_code == 422
