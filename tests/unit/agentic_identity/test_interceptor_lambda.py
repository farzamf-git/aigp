"""Interceptor Lambda entry point (stateful identity policy).

Covers the handler's authorizer resolution (DynamoDB table / seed / context
fallback), enforcement-mode selection, and request/response leg dispatch. The
handler is import-safe (no boto3 at import); the DynamoDB path is only touched
when RUN_AUTHORITY_TABLE_NAME is set.
"""

import importlib
import json
from datetime import UTC, datetime, timedelta
from types import SimpleNamespace

import pytest

from agentic_harness.shared.identity import (
    AgentIdentity,
    AuthorizationRequest,
    EnforcementMode,
    IdentityContext,
    JobIdentity,
    WorkloadIdentity,
    WorkloadKind,
)
from agentic_harness.shared.identity.aws.dynamodb import InMemoryRunAuthorityStore
from agentic_harness.shared.identity.models import RunAuthority
from agentic_harness.shared.identity.service import RunAuthorityAuthorizer
from agentic_harness_testing.aws_shapes import shaped


class _Audit:
    def write(self, event):
        del event


class _Metrics:
    def __init__(self):
        self.emitted = []

    def emit(self, name, value=1, *, dimensions=None):
        self.emitted.append((name, value, dimensions))


@pytest.fixture
def lf(monkeypatch):
    module = importlib.import_module("agentic_harness.shared.identity.integrations.lambda_function")
    # Clear the lru_cache'd service and any env between tests.
    module._service.cache_clear()
    for var in (
        "RUN_AUTHORITY_TABLE_NAME",
        "IDENTITY_SEED_AUTHORITIES",
        "IDENTITY_ENFORCEMENT_MODE",
        "AUDIT_OUTBOX_TABLE_NAME",
        "IDENTITY_ENVIRONMENT",
        "IDENTITY_GATEWAY_ARN",
        "IDENTITY_GATEWAY_AGENT_ID",
        "IDENTITY_GATEWAY_AGENT_VERSION",
        "IDENTITY_GATEWAY_ROLE_ARN",
    ):
        monkeypatch.delenv(var, raising=False)
    monkeypatch.setenv("AUDIT_OUTBOX_TABLE_NAME", "audit-outbox")
    monkeypatch.setenv("IDENTITY_ENVIRONMENT", "test")
    monkeypatch.setenv(
        "IDENTITY_GATEWAY_ARN",
        "arn:aws:bedrock-agentcore:us-west-2:123456789012:gateway/gw-1",
    )
    monkeypatch.setenv("IDENTITY_GATEWAY_AGENT_ID", "gateway")
    monkeypatch.setattr(module, "_build_audit_sink", lambda: _Audit())
    monkeypatch.setattr(module, "_build_metric_sink", lambda: _Metrics())
    yield module
    module._service.cache_clear()


def _seed_authority(version: int = 2) -> dict:
    now = datetime.now(UTC)
    return {
        "authority_id": "ra-1",
        "authority_version": version,
        "job_id": "job-1",
        "application_id": "app-1",
        "tenant_id": "t-1",
        "initiating_principal_key": "u-1",
        "purpose": "test",
        "permitted_agents": ["gateway"],
        "permitted_workloads": ["arn:aws:bedrock-agentcore:us-west-2:123456789012:gateway/gw-1"],
        "permitted_actions": ["gateway:*", "tool:*"],
        "permitted_resources": ["Tool:*"],
        "not_before": (now - timedelta(minutes=1)).isoformat(),
        "expires_at": (now + timedelta(hours=1)).isoformat(),
        "issued_at": now.isoformat(),
    }


def _legacy_seed_request() -> AuthorizationRequest:
    return AuthorizationRequest(
        context=IdentityContext(
            agent=AgentIdentity(agent_id="gateway"),
            workload=WorkloadIdentity(
                workload_id=("arn:aws:bedrock-agentcore:us-west-2:123456789012:gateway/gw-1"),
                kind=WorkloadKind.AGENTCORE,
            ),
            job=JobIdentity(
                job_id="job-1",
                application_id="app-1",
                authority_id="ra-1",
                authority_version=2,
            ),
        ),
        action="tool:list",
        resource_type="Tool",
        resource_id="calculator",
    )


def test_enforcement_mode_defaults_to_enforce(lf):
    assert lf._enforcement_mode() == EnforcementMode.ENFORCE


def test_enforcement_mode_log_only(lf, monkeypatch):
    monkeypatch.setenv("IDENTITY_ENFORCEMENT_MODE", "log_only")
    assert lf._enforcement_mode() == EnforcementMode.LOG_ONLY


def test_build_authorizer_fails_closed_without_durable_authority(lf):
    with pytest.raises(RuntimeError, match="RUN_AUTHORITY_TABLE_NAME is required"):
        lf._build_authorizer()


def test_build_authorizer_uses_seed_when_present(lf, monkeypatch):
    monkeypatch.setenv("IDENTITY_SEED_AUTHORITIES", json.dumps([_seed_authority()]))
    authorizer = lf._build_authorizer()
    assert isinstance(authorizer, RunAuthorityAuthorizer)
    assert authorizer.authorize(_legacy_seed_request()).reason == "legacy_actor_binding_rejected"


def test_build_authorizer_log_only_keeps_legacy_migration_path(lf, monkeypatch):
    monkeypatch.setenv("IDENTITY_ENFORCEMENT_MODE", "log_only")
    monkeypatch.setenv("IDENTITY_SEED_AUTHORITIES", json.dumps([_seed_authority()]))

    authorizer = lf._build_authorizer()

    assert authorizer.authorize(_legacy_seed_request()).permitted is True


def test_build_authorizer_prefers_dynamodb_table(lf, monkeypatch):
    # RUN_AUTHORITY_TABLE_NAME wins over a seed; construct the store with an
    # injected resource so no real boto3/AWS is touched.
    monkeypatch.setenv("RUN_AUTHORITY_TABLE_NAME", "run-authority")
    monkeypatch.setenv("IDENTITY_SEED_AUTHORITIES", json.dumps([_seed_authority()]))

    class _FakeResource:
        def Table(self, name):  # noqa: N802 - boto3 resource API name
            assert name == "run-authority"
            return object()

    from agentic_harness.shared.identity.aws import dynamodb as ddb

    real_init = ddb.DynamoDBRunAuthorityStore.__init__

    def _patched_init(self, table_name, **kwargs):
        real_init(self, table_name, dynamodb_resource=_FakeResource())

    monkeypatch.setattr(ddb.DynamoDBRunAuthorityStore, "__init__", _patched_init)
    authorizer = lf._build_authorizer()
    assert isinstance(authorizer, RunAuthorityAuthorizer)


def test_is_response_event_dispatch(lf):
    assert lf._is_response_event({"interceptionPoint": "RESPONSE"}) is True
    assert lf._is_response_event({"interceptionPoint": "REQUEST"}) is False
    assert lf._is_response_event({"mcp": {"gatewayResponse": {}}}) is True
    assert lf._is_response_event({"mcp": {"gatewayRequest": {}}}) is False


def test_gateway_identity_is_deployment_attested(lf, monkeypatch):
    monkeypatch.setenv(
        "IDENTITY_GATEWAY_ROLE_ARN",
        "arn:aws:iam::123456789012:role/consumer-gateway",
    )
    context = SimpleNamespace(
        aws_request_id="lambda-request",
        client_context=SimpleNamespace(
            custom={
                "GATEWAY_ARN": ("arn:aws:bedrock-agentcore:us-west-2:123456789012:gateway/gw-1"),
                "GATEWAY_ACCOUNT_ID": "123456789012",
                "REQUEST_ID": "gateway-request",
            }
        ),
    )

    identity = lf._gateway_identity({}, context)

    assert identity.agent.agent_id == "gateway"
    assert identity.agent.runtime_arn.endswith("gateway/gw-1")
    assert identity.workload.workload_id.endswith("role/consumer-gateway")
    assert identity.workload.agentcore_workload_arn.endswith("gateway/gw-1")
    assert identity.workload.environment == "test"
    assert identity.request_id == "gateway-request"


def test_gateway_identity_rejects_mismatched_agentcore_context(lf):
    context = SimpleNamespace(
        client_context=SimpleNamespace(
            custom={
                "GATEWAY_ARN": ("arn:aws:bedrock-agentcore:us-west-2:123456789012:gateway/other")
            }
        )
    )
    with pytest.raises(RuntimeError, match="does not match deployment identity"):
        lf._gateway_identity({}, context)


def test_handler_request_leg_seed_allows_matching_version(lf, monkeypatch):
    store = InMemoryRunAuthorityStore()
    store.put(RunAuthority.model_validate(_seed_authority(version=2)))
    monkeypatch.setattr(lf, "_build_authorizer", lambda: RunAuthorityAuthorizer(store))
    lf._service.cache_clear()

    headers = {
        "X-Amzn-Bedrock-AgentCore-Runtime-Custom-Job-Id": "job-1",
        "X-Amzn-Bedrock-AgentCore-Runtime-Custom-Application-Id": "app-1",
        "X-Amzn-Bedrock-AgentCore-Runtime-Custom-Authority-Id": "ra-1",
        "X-Amzn-Bedrock-AgentCore-Runtime-Custom-Authority-Version": "2",
        "X-Amzn-Bedrock-AgentCore-Runtime-Custom-Policy-Session-Id": "sess-1",
    }
    event = {
        "interceptionPoint": "REQUEST",
        "mcp": {
            "gatewayRequest": {
                "headers": headers,
                "body": {"jsonrpc": "2.0", "id": 1, "method": "tools/call", "params": {}},
            }
        },
    }
    result = lf.handler(event)
    assert result["mcp"] == {
        "transformedGatewayRequest": {"body": event["mcp"]["gatewayRequest"]["body"]}}


def test_handler_request_leg_denies_stale_version(lf, monkeypatch):
    store = InMemoryRunAuthorityStore()
    store.put(RunAuthority.model_validate(_seed_authority(version=2)))
    monkeypatch.setattr(lf, "_build_authorizer", lambda: RunAuthorityAuthorizer(store))
    lf._service.cache_clear()

    headers = {
        "X-Amzn-Bedrock-AgentCore-Runtime-Custom-Job-Id": "job-1",
        "X-Amzn-Bedrock-AgentCore-Runtime-Custom-Application-Id": "app-1",
        "X-Amzn-Bedrock-AgentCore-Runtime-Custom-Authority-Id": "ra-1",
        "X-Amzn-Bedrock-AgentCore-Runtime-Custom-Authority-Version": "1",
        "X-Amzn-Bedrock-AgentCore-Runtime-Custom-Policy-Session-Id": "sess-1",
    }
    event = {
        "interceptionPoint": "REQUEST",
        "mcp": {
            "gatewayRequest": {
                "headers": headers,
                "body": {"jsonrpc": "2.0", "id": 1, "method": "tools/call", "params": {}},
            }
        },
    }
    result = lf.handler(event)
    assert result["mcp"]["transformedGatewayResponse"]["statusCode"] == 403


def test_handler_denies_known_event_on_bootstrap_failure(lf, monkeypatch):
    def fail_audit():
        raise RuntimeError("audit sink unavailable")

    monkeypatch.setattr(lf, "_build_audit_sink", fail_audit)
    lf._service.cache_clear()
    result = lf.handler(
        {
            "mcp": {
                "gatewayRequest": {
                    "headers": {},
                    "body": {
                        "jsonrpc": "2.0",
                        "id": 1,
                        "method": "tools/list",
                        "params": {},
                    },
                }
            }
        }
    )
    assert result["mcp"]["transformedGatewayResponse"]["statusCode"] == 403


def test_cloudwatch_metric_sink_adds_environment_dimension(lf):
    @shaped("cloudwatch")
    class Client:
        def __init__(self):
            self.calls = []

        def put_metric_data(self, **kwargs):
            self.calls.append(kwargs)

    client = Client()
    sink = lf._CloudWatchMetricSink("AgenticIdentity", "prod", client=client)
    sink.emit("AuthorizationDecisions", dimensions={"outcome": "ALLOW"})

    assert client.calls == [
        {
            "Namespace": "AgenticIdentity",
            "MetricData": [
                {
                    "MetricName": "AuthorizationDecisions",
                    "Value": 1,
                    "Unit": "Count",
                    "Dimensions": [
                        {"Name": "environment", "Value": "prod"},
                        {"Name": "outcome", "Value": "ALLOW"},
                    ],
                },
                {
                    "MetricName": "AuthorizationDecisions",
                    "Value": 1,
                    "Unit": "Count",
                    "Dimensions": [{"Name": "environment", "Value": "prod"}],
                },
            ],
        }
    ]
