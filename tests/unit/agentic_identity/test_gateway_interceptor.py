import base64
import json

from agentic_harness.shared.identity import (
    DecisionEffect,
    EnforcementMode,
    IdentityService,
    StaticAuthorizer,
)
from agentic_harness.shared.identity.integrations.gateway_interceptor import (
    build_request_interceptor,
    build_response_interceptor,
)
from agentic_harness.shared.identity.models import (
    AgentIdentity,
    IdentityContext,
    WorkloadIdentity,
    WorkloadKind,
)
from agentic_harness.shared.identity.propagation import (
    POLICY_SESSION_HEADER,
    RUNTIME_AUTHORITY_ID_HEADER,
    RUNTIME_AUTHORITY_VERSION_HEADER,
    RUNTIME_JOB_ID_HEADER,
)


class Audit:
    def __init__(self):
        self.events = []

    def write(self, event):
        self.events.append(event)


def _gateway_identity():
    gateway_arn = "arn:aws:bedrock-agentcore:us-west-2:123456789012:gateway/gw"
    return IdentityContext(
        agent=AgentIdentity(agent_id="gateway", runtime_arn=gateway_arn),
        workload=WorkloadIdentity(
            workload_id="gateway-role",
            kind=WorkloadKind.AGENTCORE,
            agentcore_workload_arn=gateway_arn,
        ),
    )


def _headers():
    return {
        POLICY_SESSION_HEADER: "12345678-1234-1234-1234-123456789012",
        RUNTIME_JOB_ID_HEADER: "job-1",
        RUNTIME_AUTHORITY_ID_HEADER: "ra-1",
        RUNTIME_AUTHORITY_VERSION_HEADER: "1",
    }


def test_mcp_interceptor_allows_and_audits_tool():
    audit = Audit()
    service = IdentityService(
        mode=EnforcementMode.ENFORCE,
        authorizer=StaticAuthorizer(DecisionEffect.ALLOW),
        audit_sink=audit,
    )
    event = {
        "interceptorInputVersion": "1.0",
        "mcp": {
            "gatewayRequest": {
                "headers": _headers(),
                "body": {
                    "jsonrpc": "2.0",
                    "id": 7,
                    "method": "tools/call",
                    "params": {"name": "credit___lookup", "arguments": {}},
                },
            }
        },
    }
    result = build_request_interceptor(service, base_identity=lambda _: _gateway_identity())(event)
    assert result == {
        "interceptorOutputVersion": "1.0",
        "mcp": {"transformedGatewayRequest": {"body": event["mcp"]["gatewayRequest"]["body"]}},
    }
    assert audit.events[0].resource_key == "credit___lookup"


def test_mcp_interceptor_records_exact_target_context():
    captured = []

    class Authorizer:
        def authorize(self, request):
            captured.append(request)
            from agentic_harness.shared.identity import AuthorizationDecision

            return AuthorizationDecision(effect=DecisionEffect.ALLOW, reason="allowed")

    service = IdentityService(
        mode=EnforcementMode.ENFORCE,
        authorizer=Authorizer(),
        audit_sink=Audit(),
    )
    event = {
        "mcp": {
            "gatewayRequest": {
                "headers": _headers(),
                "body": {
                    "jsonrpc": "2.0",
                    "id": 8,
                    "method": "tools/call",
                    "params": {"name": "credit-bureau___lookup", "arguments": {}},
                },
            }
        }
    }

    assert (
        build_request_interceptor(service, base_identity=lambda _: _gateway_identity())(event)[
            "mcp"
        ]
        == {"transformedGatewayRequest": {"body": event["mcp"]["gatewayRequest"]["body"]}}
    )
    assert captured[0].resource == "Tool:credit-bureau___lookup"
    assert captured[0].attributes == {
        "gateway_arn": ("arn:aws:bedrock-agentcore:us-west-2:123456789012:gateway/gw"),
        "interceptor_leg": "request",
        "target_name": "credit-bureau",
    }


def test_http_response_without_request_authorizes_gateway_release():
    captured = []

    class Authorizer:
        def authorize(self, request):
            captured.append(request)
            from agentic_harness.shared.identity import AuthorizationDecision

            return AuthorizationDecision(effect=DecisionEffect.ALLOW, reason="allowed")

    base = _gateway_identity()
    gateway_arn = base.workload.agentcore_workload_arn
    service = IdentityService(
        mode=EnforcementMode.ENFORCE,
        authorizer=Authorizer(),
        audit_sink=Audit(),
    )
    event = {
        "http": {
            "gatewayRequest": None,
            "gatewayResponse": {
                "headers": _headers(),
                "body": base64.b64encode(json.dumps({"result": "ok"}).encode()).decode(),
            },
        }
    }

    result = build_response_interceptor(service, base_identity=lambda _: base)(event)
    assert result["http"] == {}
    assert captured[0].action == "gateway:response"
    assert captured[0].resource == f"Gateway:{gateway_arn}"
    assert captured[0].attributes["interceptor_leg"] == "response"


def test_mcp_interceptor_short_circuits_deny_without_reason_details():
    service = IdentityService(
        mode=EnforcementMode.ENFORCE,
        authorizer=StaticAuthorizer(DecisionEffect.DENY, "cross_tenant"),
        audit_sink=Audit(),
    )
    event = {
        "mcp": {
            "gatewayRequest": {
                "headers": _headers(),
                "body": {"jsonrpc": "2.0", "id": 1, "method": "tools/call", "params": {}},
            }
        }
    }
    result = build_request_interceptor(service)(event)
    assert result["mcp"]["transformedGatewayResponse"]["statusCode"] == 403
    assert result["mcp"]["transformedGatewayResponse"]["body"]["error"]["message"] == (
        "Access denied"
    )


def test_http_interceptor_decodes_body_and_returns_base64_error():
    service = IdentityService(
        mode=EnforcementMode.ENFORCE,
        authorizer=StaticAuthorizer(DecisionEffect.DENY),
        audit_sink=Audit(),
    )
    event = {
        "http": {
            "gatewayRequest": {
                "path": "/extractor/invocations",
                "httpMethod": "POST",
                "headers": _headers(),
                "body": base64.b64encode(json.dumps({"prompt": "x"}).encode()).decode(),
            }
        }
    }
    result = build_request_interceptor(service)(event)
    response = result["http"]["transformedGatewayResponse"]
    assert response["statusCode"] == 403
    assert json.loads(base64.b64decode(response["body"]))["error"] == "access_denied"


def test_response_interceptor_allows_and_passes_through():
    service = IdentityService(
        mode=EnforcementMode.ENFORCE,
        authorizer=StaticAuthorizer(DecisionEffect.ALLOW),
        audit_sink=Audit(),
    )
    event = {
        "mcp": {
            "gatewayRequest": {
                "headers": _headers(),
                "body": {"jsonrpc": "2.0", "id": 3, "method": "tools/call", "params": {}},
            },
            "gatewayResponse": {"headers": _headers(), "body": {"result": "ok"}},
        }
    }
    result = build_response_interceptor(service, base_identity=lambda _: _gateway_identity())(event)
    assert result == {
        "interceptorOutputVersion": "1.0",
        "mcp": {"transformedGatewayResponse": {
            "body": event["mcp"]["gatewayResponse"]["body"], "statusCode": 200}},
    }


def test_request_interceptor_fails_closed_without_trusted_gateway_actor():
    service = IdentityService(
        mode=EnforcementMode.ENFORCE,
        authorizer=StaticAuthorizer(DecisionEffect.ALLOW),
        audit_sink=Audit(),
    )
    event = {
        "mcp": {
            "gatewayRequest": {
                "headers": _headers(),
                "body": {"jsonrpc": "2.0", "id": 10, "method": "tools/list", "params": {}},
            }
        }
    }
    result = build_request_interceptor(service)(event)
    assert result["mcp"]["transformedGatewayResponse"]["statusCode"] == 403


def test_response_interceptor_denies_fail_closed():
    service = IdentityService(
        mode=EnforcementMode.ENFORCE,
        authorizer=StaticAuthorizer(DecisionEffect.DENY, "authority_revoked"),
        audit_sink=Audit(),
    )
    event = {
        "mcp": {
            "gatewayRequest": {
                "headers": _headers(),
                "body": {"jsonrpc": "2.0", "id": 4, "method": "tools/call", "params": {}},
            },
            "gatewayResponse": {"headers": _headers(), "body": {"result": "leak"}},
        }
    }
    result = build_response_interceptor(service)(event)
    assert result["mcp"]["transformedGatewayResponse"]["statusCode"] == 403


def test_response_interceptor_fails_closed_on_malformed_event():
    service = IdentityService(
        mode=EnforcementMode.ENFORCE,
        authorizer=StaticAuthorizer(DecisionEffect.ALLOW),
        audit_sink=Audit(),
    )
    # No mcp/http key -> _kind raises -> fail closed rather than leak.
    event = {"unexpected": {}}
    try:
        build_response_interceptor(service)(event)
        raise AssertionError("expected the interceptor to raise on an unknown event")
    except ValueError:
        pass


def test_request_interceptor_denies_revoked_authority_when_store_backed():
    """A revoked-but-present authority must deny at the interceptor leg.

    The interceptor authorizes via the injected IdentityService. When that service
    is wired with a store-backed RunAuthorityAuthorizer (the production wiring), a
    request carrying a still-present authority version that has since been revoked
    is caught here — closing the staleness gap where a context-only authorizer
    would only check version *presence*.
    """
    from datetime import UTC, datetime, timedelta

    from agentic_harness.shared.identity import RunAuthority, RunAuthorityAuthorizer
    from agentic_harness.shared.identity.aws.dynamodb import InMemoryRunAuthorityStore

    now = datetime.now(UTC)
    store = InMemoryRunAuthorityStore()
    common = dict(
        authority_id="ra-1",
        job_id="job-1",
        application_id="app-1",
        tenant_id="tenant-1",
        initiating_principal_key="user-1",
        purpose="test",
        permitted_actions=("gateway:*",),
        permitted_resources=("Tool:*",),
        not_before=now - timedelta(seconds=1),
        expires_at=now + timedelta(hours=1),
    )
    store.put(RunAuthority(authority_version=1, **common))
    # Revoke -> latest becomes a REVOKED v2; the request still carries v1.
    store.revoke("ra-1")

    service = IdentityService(
        mode=EnforcementMode.ENFORCE,
        authorizer=RunAuthorityAuthorizer(store),
        audit_sink=Audit(),
    )
    event = {
        "mcp": {
            "gatewayRequest": {
                "headers": _headers(),  # carries authority-id ra-1, version 1
                "body": {"jsonrpc": "2.0", "id": 9, "method": "tools/call", "params": {}},
            }
        }
    }
    result = build_request_interceptor(service)(event)
    # Denied: the store's latest version (2) != the request's pinned version (1).
    assert result["mcp"]["transformedGatewayResponse"]["statusCode"] == 403
