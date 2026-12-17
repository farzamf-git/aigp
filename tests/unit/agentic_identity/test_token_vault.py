"""Token Vault / OBO adapters for AgentCore Identity.

Exercises the workload-identity + OAuth2 credential-provider managers and the
on-behalf-of token exchange against a fake AgentCore client, so the module's
request shaping, idempotency, and result mapping are covered without AWS.
"""

import pytest

from agentic_harness.shared.identity.aws.token_vault import (
    Oauth2CredentialProviderManager,
    OutboundWebIdentityFederation,
    WorkloadAccessToken,
    WorkloadIdentityManager,
)
from agentic_harness_testing.aws_shapes import shaped


class _ClientError(Exception):
    def __init__(self, code):
        super().__init__(code)
        self.response = {"Error": {"Code": code}}


@shaped("bedrock-agentcore-control")
class FakeControl:
    """Shape-checked fake AgentCore control client for workload identities and OAuth2 providers."""

    def __init__(self, *, conflict_on=(), not_found_on=()):
        self.calls = []
        self._conflict_on = set(conflict_on)
        self._not_found_on = set(not_found_on)

    def _record(self, op, kwargs):
        self.calls.append((op, kwargs))

    def create_workload_identity(self, **kwargs):
        self._record("create_workload_identity", kwargs)
        if "create_workload_identity" in self._conflict_on:
            raise _ClientError("ConflictException")
        return {"workloadIdentityArn": f"arn:wi/{kwargs['name']}", "name": kwargs["name"]}

    def get_workload_identity(self, **kwargs):
        self._record("get_workload_identity", kwargs)
        return {"workloadIdentityArn": f"arn:wi/{kwargs['name']}"}

    def delete_workload_identity(self, **kwargs):
        self._record("delete_workload_identity", kwargs)
        if "delete_workload_identity" in self._not_found_on:
            raise _ClientError("ResourceNotFoundException")

    def create_oauth2_credential_provider(self, **kwargs):
        self._record("create_oauth2_credential_provider", kwargs)
        if "create_oauth2_credential_provider" in self._conflict_on:
            raise _ClientError("ConflictException")
        return {"credentialProviderArn": f"arn:cp/{kwargs['name']}", "name": kwargs["name"]}

    def get_oauth2_credential_provider(self, **kwargs):
        self._record("get_oauth2_credential_provider", kwargs)
        return {"credentialProviderArn": f"arn:cp/{kwargs['name']}"}

    def delete_oauth2_credential_provider(self, **kwargs):
        self._record("delete_oauth2_credential_provider", kwargs)


@shaped("bedrock-agentcore")
class FakeData:
    """Shape-checked fake AgentCore data client for workload and resource tokens."""

    def __init__(self, *, fail_on=()):
        self.calls = []
        self._fail_on = set(fail_on)

    def get_workload_access_token(self, **kwargs):
        self.calls.append(("get_workload_access_token", kwargs))
        if "get_workload_access_token" in self._fail_on:
            raise _ClientError("AccessDeniedException")
        return {"workloadAccessToken": "wat-standalone"}

    def get_workload_access_token_for_jwt(self, **kwargs):
        self.calls.append(("get_workload_access_token_for_jwt", kwargs))
        if "get_workload_access_token_for_jwt" in self._fail_on:
            raise _ClientError("ValidationException")
        return {"workloadAccessToken": "wat-obo"}

    def get_resource_oauth2_token(self, **kwargs):
        self.calls.append(("get_resource_oauth2_token", kwargs))
        if "get_resource_oauth2_token" in self._fail_on:
            raise _ClientError("DependencyFailedException")
        return {"accessToken": "downstream-token", "sessionStatus": "COMPLETED"}


class CaptureAudit:
    """Audit sink that keeps every event."""

    def __init__(self):
        self.events = []

    def write(self, event):
        """Keep the event."""
        self.events.append(event)


class CaptureMetrics:
    """Metrics sink that keeps every emitted metric."""

    def __init__(self):
        self.events = []

    def emit(self, name, value=1, *, dimensions=None):
        """Keep the metric name, value and dimensions."""
        self.events.append((name, value, dimensions or {}))


# --- WorkloadIdentityManager -------------------------------------------------


def test_ensure_workload_identity_creates_and_returns_arn():
    control = FakeControl()
    mgr = WorkloadIdentityManager(control_client=control, data_client=FakeData())
    arn = mgr.ensure_workload_identity("agent-wl", allowed_oauth2_return_urls=("https://cb",))
    assert arn == "arn:wi/agent-wl"
    op, kwargs = control.calls[0]
    assert op == "create_workload_identity"
    assert kwargs["allowedResourceOauth2ReturnUrls"] == ["https://cb"]


def test_ensure_workload_identity_idempotent_on_conflict():
    control = FakeControl(conflict_on={"create_workload_identity"})
    mgr = WorkloadIdentityManager(control_client=control, data_client=FakeData())
    arn = mgr.ensure_workload_identity("agent-wl")
    assert arn == "arn:wi/agent-wl"
    assert [op for op, _ in control.calls] == [
        "create_workload_identity",
        "get_workload_identity",
    ]


def test_workload_access_token_standalone():
    data = FakeData()
    mgr = WorkloadIdentityManager(control_client=FakeControl(), data_client=data)
    token = mgr.workload_access_token("agent-wl")
    assert token.token == "wat-standalone"
    assert token.on_behalf_of_user is False
    assert data.calls[0][0] == "get_workload_access_token"


def test_workload_access_token_on_behalf_of_user_jwt():
    data = FakeData()
    mgr = WorkloadIdentityManager(control_client=FakeControl(), data_client=data)
    token = mgr.workload_access_token("agent-wl", user_jwt="user.jwt.here")
    assert token.token == "wat-obo"
    assert token.on_behalf_of_user is True
    op, kwargs = data.calls[0]
    assert op == "get_workload_access_token_for_jwt"
    assert kwargs == {"workloadName": "agent-wl", "userToken": "user.jwt.here"}


def test_managed_runtime_adopts_propagated_wat_without_reminting() -> None:
    data = FakeData()
    manager = WorkloadIdentityManager(
        control_client=FakeControl(),
        data_client=data,
    )

    token = manager.managed_runtime_token(
        "propagated-wat",
        workload_name="agent-wl",
        on_behalf_of_user=True,
    )

    assert token.token == "propagated-wat"
    assert token.on_behalf_of_user is True
    assert data.calls == []


def test_managed_runtime_requires_explicit_user_binding_classification() -> None:
    manager = WorkloadIdentityManager(
        control_client=FakeControl(),
        data_client=FakeData(),
    )

    with pytest.raises(ValueError, match="explicitly classified"):
        manager.managed_runtime_token("propagated-wat", workload_name="agent-wl")


def test_self_hosted_runtime_exchanges_validated_jwt_for_wat() -> None:
    data = FakeData()
    manager = WorkloadIdentityManager(
        control_client=FakeControl(),
        data_client=data,
    )

    token = manager.self_hosted_jwt_token(
        "agent-wl",
        user_jwt="validated.jwt",
    )

    assert token.token == "wat-obo"
    assert data.calls[0] == (
        "get_workload_access_token_for_jwt",
        {"workloadName": "agent-wl", "userToken": "validated.jwt"},
    )


def test_workload_token_success_and_failure_emit_bounded_evidence():
    audit = CaptureAudit()
    metrics = CaptureMetrics()
    manager = WorkloadIdentityManager(
        control_client=FakeControl(),
        data_client=FakeData(fail_on={"get_workload_access_token_for_jwt"}),
        audit_sink=audit,
        metric_sink=metrics,
    )

    manager.workload_access_token("agent-wl")
    try:
        manager.workload_access_token("agent-wl", user_jwt="secret.jwt.value")
    except _ClientError:
        pass

    assert [event.outcome for event in audit.events] == ["ALLOW", "DENY"]
    assert {event.attributes["flow"] for event in audit.events} == {
        "workload",
        "delegated_jwt",
    }
    assert "secret.jwt.value" not in repr(audit.events)
    assert all(name == "TokenTransportDecisions" for name, _, _ in metrics.events)


def test_delete_workload_identity_ignores_not_found():
    control = FakeControl(not_found_on={"delete_workload_identity"})
    mgr = WorkloadIdentityManager(control_client=control, data_client=FakeData())
    mgr.delete_workload_identity("agent-wl")  # must not raise


# --- Oauth2CredentialProviderManager ----------------------------------------


def test_ensure_custom_provider_builds_discovery_config():
    control = FakeControl()
    mgr = Oauth2CredentialProviderManager(control_client=control, data_client=FakeData())
    arn = mgr.ensure_custom_provider(
        "cognito-dev",
        discovery_url="https://issuer/.well-known/openid-configuration",
        client_id="cid",
        client_secret="secret",
    )
    assert arn == "arn:cp/cognito-dev"
    op, kwargs = control.calls[0]
    assert op == "create_oauth2_credential_provider"
    assert kwargs["credentialProviderVendor"] == "CustomOauth2"
    cfg = kwargs["oauth2ProviderConfigInput"]["customOauth2ProviderConfig"]
    assert cfg["oauthDiscovery"]["discoveryUrl"].endswith("openid-configuration")
    assert cfg["clientId"] == "cid"


def test_ensure_custom_provider_configures_agentcore_obo_exchange():
    control = FakeControl()
    manager = Oauth2CredentialProviderManager(
        control_client=control,
        data_client=FakeData(),
    )

    manager.ensure_custom_provider(
        "obo-provider",
        discovery_url="https://issuer/.well-known/openid-configuration",
        client_id="client",
        client_secret="secret",
        on_behalf_of_grant_type="TOKEN_EXCHANGE",
        actor_token_content="M2M",
        actor_token_scopes=("actor.read",),
    )

    config = control.calls[0][1]["oauth2ProviderConfigInput"]["customOauth2ProviderConfig"]
    assert config["clientAuthenticationMethod"] == "CLIENT_SECRET_BASIC"
    assert config["onBehalfOfTokenExchangeConfig"] == {
        "grantType": "TOKEN_EXCHANGE",
        "tokenExchangeGrantTypeConfig": {
            "actorTokenContent": "M2M",
            "actorTokenScopes": ["actor.read"],
        },
    }


def test_ensure_custom_provider_idempotent_on_conflict():
    control = FakeControl(conflict_on={"create_oauth2_credential_provider"})
    mgr = Oauth2CredentialProviderManager(control_client=control, data_client=FakeData())
    arn = mgr.ensure_custom_provider(
        "cognito-dev",
        discovery_url="https://i/.well-known/openid-configuration",
        client_id="c",
        client_secret="s",
    )
    assert arn == "arn:cp/cognito-dev"
    assert [op for op, _ in control.calls][-1] == "get_oauth2_credential_provider"


def test_exchange_on_behalf_of_returns_downstream_token():
    data = FakeData()
    mgr = Oauth2CredentialProviderManager(control_client=FakeControl(), data_client=data)
    result = mgr.exchange_on_behalf_of(
        workload_identity_token="wat-obo",
        provider_name="cognito-dev",
        scopes=("consumer-api/applications.read",),
        audiences=("consumer-api",),
    )
    assert result.access_token == "downstream-token"
    assert result.session_status == "COMPLETED"
    op, kwargs = data.calls[0]
    assert op == "get_resource_oauth2_token"
    assert kwargs["workloadIdentityToken"] == "wat-obo"
    assert kwargs["resourceCredentialProviderName"] == "cognito-dev"
    assert kwargs["oauth2Flow"] == "ON_BEHALF_OF_TOKEN_EXCHANGE"
    assert kwargs["scopes"] == ["consumer-api/applications.read"]


def test_exchange_on_behalf_of_supports_audience_resource_and_session_fields():
    data = FakeData()
    manager = Oauth2CredentialProviderManager(
        control_client=FakeControl(),
        data_client=data,
    )

    result = manager.exchange_on_behalf_of(
        workload_identity_token="wat-obo",
        provider_name="custom-provider",
        scopes=("consumer.read",),
        session_uri="urn:ietf:params:oauth:request_uri:session-1",
        custom_parameters={"subject_token_type": "jwt"},
        resources=("https://resource.example",),
        audiences=("consumer-api",),
    )

    assert result.session_uri is None
    _, request = data.calls[0]
    assert request["sessionUri"].endswith("session-1")
    assert request["resources"] == ["https://resource.example"]
    assert request["audiences"] == ["consumer-api"]
    assert request["customParameters"] == {"subject_token_type": "jwt"}


def test_exchange_failure_emits_bounded_audit_without_tokens():
    audit = CaptureAudit()
    metrics = CaptureMetrics()
    manager = Oauth2CredentialProviderManager(
        control_client=FakeControl(),
        data_client=FakeData(fail_on={"get_resource_oauth2_token"}),
        audit_sink=audit,
        metric_sink=metrics,
    )

    try:
        manager.exchange_on_behalf_of(
            workload_identity_token="secret-wat",
            provider_name="provider",
            scopes=("consumer.read",),
            audiences=("consumer-api",),
        )
    except _ClientError:
        pass

    assert audit.events[0].outcome == "DENY"
    assert audit.events[0].reason_class == "DependencyFailedException"
    assert "secret-wat" not in repr(audit.events)
    assert metrics.events[0][2]["flow"] == "on_behalf_of_token_exchange"


def test_exchange_surfaces_authorization_url_for_consent():
    @shaped("bedrock-agentcore")
    class _ConsentData(FakeData):
        def get_resource_oauth2_token(self, **kwargs):
            return {"authorizationUrl": "https://issuer/authorize?x=1", "sessionStatus": "PENDING"}

    mgr = Oauth2CredentialProviderManager(control_client=FakeControl(), data_client=_ConsentData())
    result = mgr.exchange_on_behalf_of(
        workload_identity_token="wat",
        provider_name="p",
        scopes=("s",),
        audiences=("consumer-api",),
        resource_return_url="https://app/callback",
    )
    # The 3LO human-consent leg surfaces an authorization URL rather than a token.
    assert result.access_token is None
    assert result.authorization_url == "https://issuer/authorize?x=1"
    assert result.session_status == "PENDING"
    assert result.session_uri is None


def test_obo_exchange_rejects_missing_exact_audience() -> None:
    manager = Oauth2CredentialProviderManager(
        control_client=FakeControl(),
        data_client=FakeData(),
    )

    try:
        manager.exchange_on_behalf_of(
            workload_identity_token="wat",
            provider_name="provider",
            scopes=("read",),
        )
    except ValueError as error:
        assert "exact downstream audience" in str(error)
    else:
        raise AssertionError("OBO exchange without audience must fail closed")


def test_safe_user_obo_requires_jwt_bound_wat_and_exact_scope() -> None:
    data = FakeData()
    manager = Oauth2CredentialProviderManager(
        control_client=FakeControl(),
        data_client=data,
    )

    with pytest.raises(ValueError, match="JWT-bound"):
        manager.exchange_user_on_behalf_of(
            workload_access_token=WorkloadAccessToken(
                token="workload-only",
                workload_name="agent-wl",
                on_behalf_of_user=False,
            ),
            provider_name="provider",
            scopes=("consumer.read",),
            audience="consumer-api",
        )

    result = manager.exchange_user_on_behalf_of(
        workload_access_token=WorkloadAccessToken(
            token="jwt-bound-wat",
            workload_name="agent-wl",
            on_behalf_of_user=True,
        ),
        provider_name="provider",
        scopes=("consumer.read",),
        audience="consumer-api",
        resource="https://api.example",
    )

    assert result.access_token == "downstream-token"
    request = data.calls[-1][1]
    assert request["audiences"] == ["consumer-api"]
    assert request["resources"] == ["https://api.example"]


def test_outbound_web_identity_checks_readiness_and_audience_before_sts() -> None:
    @shaped("iam")
    class _Iam:
        def get_outbound_web_identity_federation_info(self):
            return {
                "IssuerIdentifier": "https://issuer.tokens.aws.example",
                "JwtVendingEnabled": True,
            }

    @shaped("sts")
    class _Sts:
        def __init__(self):
            self.request = None

        def get_web_identity_token(self, **kwargs):
            self.request = kwargs
            return {"WebIdentityToken": "jwt", "Expiration": "later"}

    sts = _Sts()
    federation = OutboundWebIdentityFederation(
        allowed_audiences=("api://approved",),
        iam_client=_Iam(),
        sts_client=sts,
    )

    token = federation.issue(
        audience="api://approved",
        duration_seconds=600,
        tags={"agentic:workload_ref": "opaque-workload"},
    )

    assert token.audience == "api://approved"
    assert sts.request == {
        "Audience": ["api://approved"],
        "DurationSeconds": 600,
        "SigningAlgorithm": "RS256",
        "Tags": [
            {"Key": "agentic:workload_ref", "Value": "opaque-workload"},
        ],
    }

    try:
        federation.issue(audience="api://unapproved")
    except ValueError as error:
        assert "not allowlisted" in str(error)
    else:
        raise AssertionError("unapproved outbound audience must fail closed")


def test_outbound_web_identity_validates_current_ga_shape_limits() -> None:
    with pytest.raises(ValueError, match="at most ten"):
        OutboundWebIdentityFederation(
            allowed_audiences=tuple(f"api://service-{index}" for index in range(11)),
            iam_client=object(),
            sts_client=object(),
        )
    federation = OutboundWebIdentityFederation(
        allowed_audiences=("api://service",),
        iam_client=object(),
        sts_client=object(),
    )
    with pytest.raises(ValueError, match="60-3600"):
        federation.issue(audience="api://service", duration_seconds=3_601)
    with pytest.raises(ValueError, match="RS256 or ES384"):
        federation.issue(audience="api://service", signing_algorithm="ES256")


def _gateway_signer(data, wat="wat-runtime"):
    from agentic_harness.shared.identity.integrations.agentcore.token_vault import (
        TokenVaultGatewaySigner,
    )

    manager = Oauth2CredentialProviderManager(control_client=FakeControl(), data_client=data)
    return TokenVaultGatewaySigner("example-agent-gateway", ("example-gateway/invoke",), lambda: wat,
                                   manager=manager)


def test_gateway_signer_mints_an_m2m_bearer_from_the_invocation_wat():
    data = FakeData()
    headers = _gateway_signer(data)(
        method="POST", url="https://gw.example/mcp", body=b"{}", service="bedrock-agentcore", region="us-west-2",
        headers={"Content-Type": "application/json", "authorization": "stale", "traceparent": "00-a-b-01"})
    assert headers == {"Content-Type": "application/json", "traceparent": "00-a-b-01",
                       "Authorization": "Bearer downstream-token"}
    op, kwargs = data.calls[0]
    assert op == "get_resource_oauth2_token"
    assert kwargs == {"workloadIdentityToken": "wat-runtime", "resourceCredentialProviderName":
                      "example-agent-gateway", "scopes": ["example-gateway/invoke"], "oauth2Flow": "M2M"}


@pytest.mark.parametrize("wat,url", [(None, "https://gw.example/mcp"), ("", "https://gw.example/mcp"),
                                     ("wat-runtime", "http://gw.example/mcp")])
def test_gateway_signer_fails_closed_without_wat_or_https(wat, url):
    from agentic_harness.shared.identity.errors import AuthenticationError

    data = FakeData()
    with pytest.raises(AuthenticationError):
        _gateway_signer(data, wat)(method="POST", url=url, body=b"", service="bedrock-agentcore", region="us-west-2")
    assert data.calls == []


@pytest.mark.parametrize("token", [None, "", "a b", "tok\r\nX-Injected: 1"])
def test_gateway_signer_refuses_an_unusable_vault_token(token):
    from agentic_harness.shared.identity.errors import AuthenticationError

    @shaped("bedrock-agentcore")
    class Data(FakeData):
        def get_resource_oauth2_token(self, **kwargs):
            return {"accessToken": token}

    with pytest.raises(AuthenticationError):
        _gateway_signer(Data())(method="POST", url="https://gw.example/mcp", body=b"", service="bedrock-agentcore",
                                region="us-west-2")


def test_gateway_signer_passes_vault_errors_through_unchanged():
    data = FakeData(fail_on={"get_resource_oauth2_token"})
    with pytest.raises(_ClientError):
        _gateway_signer(data)(method="POST", url="https://gw.example/mcp", body=b"", service="bedrock-agentcore",
                              region="us-west-2")


def test_gateway_client_tool_call_carries_the_vault_bearer_not_sigv4():
    """Hop agent -> Gateway: the public client sends the Token Vault bearer on the MCP call."""
    import json

    from agentic_harness.control_plane.gateway import AgenticGatewayClient
    from agentic_harness.control_plane.gateway.transport.http import (
        GatewayHttpResponse,
        HttpTransport,
    )

    class Transport(HttpTransport):
        def __init__(self):
            super().__init__()
            self.requests = []

        def post(self, **kwargs):
            self.requests.append(kwargs)
            rpc = {"jsonrpc": "2.0", "id": json.loads(kwargs["body"])["id"],
                   "result": {"structuredContent": {"ok": True, "results": []}}}
            return GatewayHttpResponse(status_code=200, headers={"content-type": "application/json"},
                                       text=json.dumps(rpc))

    transport = Transport()
    gateway = AgenticGatewayClient("https://gw.example/mcp", "us-west-2", signer=_gateway_signer(FakeData()),
                                   transport=transport)
    gateway.call_tool("search___docs", {"query": "q"})
    sent = transport.requests[0]["headers"]
    assert sent["Authorization"] == "Bearer downstream-token"
    assert not any(key.lower() in {"x-amz-date", "x-amz-security-token"} for key in sent)


def test_gateway_signer_reads_the_runtime_template_references_and_fails_closed_without_them():
    from agentic_harness.shared.identity.integrations.agentcore.token_vault import (
        TokenVaultGatewaySigner,
    )

    data = FakeData()
    manager = Oauth2CredentialProviderManager(control_client=FakeControl(), data_client=data)
    environ = {"AIGP_GATEWAY_CREDENTIAL_PROVIDER": "p", "AIGP_GATEWAY_SCOPE": "example-gateway/invoke"}
    TokenVaultGatewaySigner.from_environ(environ, lambda: "wat", manager=manager)(
        method="POST", url="https://gw.example/mcp", body=b"", service="bedrock-agentcore", region="us-west-2")
    assert data.calls[0][1]["resourceCredentialProviderName"] == "p"
    with pytest.raises(KeyError):
        TokenVaultGatewaySigner.from_environ({"AIGP_GATEWAY_SCOPE": "s"}, lambda: "wat", manager=manager)
