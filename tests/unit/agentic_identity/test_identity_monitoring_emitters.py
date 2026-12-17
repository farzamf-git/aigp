"""Operational monitoring emitters for the identity layer (identity authorization).

Covers the metric publishers that back the CloudWatch alarms in
infra/cloudformation/governance/agentic-identity.yaml:
  * MissingIdentityContext / DecisionFlip  (IdentityService.authorize)
  * TokenProviderFailure                   (OidcTokenVerifier)
  * InterceptorFailure                     (gateway interceptors)
"""

from datetime import UTC, datetime, timedelta

import jwt
import pytest
from cryptography.hazmat.primitives.asymmetric import rsa

from agentic_harness.shared.identity import (
    AuthorizationDecision,
    AuthorizationRequest,
    DecisionEffect,
    EnforcementMode,
    IdentityService,
)
from agentic_harness.shared.identity.errors import AuthenticationError, AuthorizationDenied
from agentic_harness.shared.identity.integrations.gateway_interceptor import (
    build_request_interceptor,
)
from agentic_harness.shared.identity.models import (
    AgentIdentity,
    IdentityContext,
    WorkloadIdentity,
    WorkloadKind,
)
from agentic_harness.shared.identity.oidc import OidcTokenVerifier


class CaptureSink:
    """Record every metric emission for assertion."""

    def __init__(self) -> None:
        self.emitted: list[tuple[str, dict[str, str] | None]] = []

    def emit(self, name, value=1, *, dimensions=None):
        del value
        self.emitted.append((name, dimensions))

    def names(self) -> list[str]:
        return [name for name, _ in self.emitted]


class _ReasonAuthorizer:
    def __init__(self, effect: DecisionEffect, reason: str) -> None:
        self._effect = effect
        self._reason = reason

    def authorize(self, request: AuthorizationRequest) -> AuthorizationDecision:
        del request
        return AuthorizationDecision(effect=self._effect, reason=self._reason)


def _request() -> AuthorizationRequest:
    return AuthorizationRequest(
        context=IdentityContext(),
        action="phase:run",
        resource_type="Application",
        resource_id="app-1",
    )


# --- IdentityService: MissingIdentityContext + DecisionFlip ------------------


def test_missing_context_reason_emits_missing_identity_context():
    sink = CaptureSink()
    service = IdentityService(
        mode=EnforcementMode.LOG_ONLY,
        authorizer=_ReasonAuthorizer(DecisionEffect.DENY, "job_missing"),
        metric_sink=sink,
        audit_required=False,
    )
    service.authorize(_request())
    assert "MissingIdentityContext" in sink.names()
    # job_missing is also a MissingJobAuthority signal (kept for back-compat).
    assert "MissingJobAuthority" in sink.names()


def test_log_only_deny_emits_decision_flip_with_reason():
    sink = CaptureSink()
    service = IdentityService(
        mode=EnforcementMode.LOG_ONLY,
        authorizer=_ReasonAuthorizer(DecisionEffect.DENY, "tenant_mismatch"),
        metric_sink=sink,
        audit_required=False,
    )
    service.authorize(_request())
    flips = [dims for name, dims in sink.emitted if name == "DecisionFlip"]
    assert flips == [{"reason": "tenant_mismatch"}]
    # A non-missing-context reason must NOT publish MissingIdentityContext.
    assert "MissingIdentityContext" not in sink.names()


def test_enforce_deny_does_not_emit_decision_flip():
    sink = CaptureSink()
    service = IdentityService(
        mode=EnforcementMode.ENFORCE,
        authorizer=_ReasonAuthorizer(DecisionEffect.DENY, "tenant_mismatch"),
        metric_sink=sink,
        audit_required=False,
    )
    with pytest.raises(AuthorizationDenied):
        service.authorize(_request())
    assert "DecisionFlip" not in sink.names()


def test_allow_emits_no_failure_signals():
    sink = CaptureSink()
    service = IdentityService(
        mode=EnforcementMode.ENFORCE,
        authorizer=_ReasonAuthorizer(DecisionEffect.ALLOW, "ok"),
        metric_sink=sink,
        audit_required=False,
    )
    service.authorize(_request())
    assert "DecisionFlip" not in sink.names()
    assert "MissingIdentityContext" not in sink.names()


# --- OidcTokenVerifier: TokenProviderFailure ---------------------------------


class _SigningKey:
    def __init__(self, key):
        self.key = key


class _Jwks:
    def __init__(self, public_key):
        self.public_key = public_key

    def get_signing_key_from_jwt(self, token):
        del token
        return _SigningKey(self.public_key)


def _oidc(sink, **updates):
    private_key = rsa.generate_private_key(public_exponent=65537, key_size=2048)
    arguments = {
        "discovery_url": "https://issuer.example/.well-known/openid-configuration",
        "allowed_audiences": ("consumer-api",),
        "allowed_clients": ("portal",),
        "allowed_scopes": ("applications:read",),
        "metric_sink": sink,
    }
    arguments.update(updates)
    verifier = OidcTokenVerifier(**arguments)
    verifier.__dict__["discovery"] = {
        "issuer": "https://issuer.example",
        "jwks_uri": "https://issuer.example/jwks",
    }
    verifier.__dict__["jwks_client"] = _Jwks(private_key.public_key())
    return verifier, private_key


def _token(private_key, **updates):
    now = datetime.now(UTC)
    claims = {
        "iss": "https://issuer.example",
        "sub": "opaque-user",
        "aud": "consumer-api",
        "client_id": "portal",
        "scope": "applications:read",
        "token_use": "access",
        "iat": int(now.timestamp()),
        "exp": int((now + timedelta(minutes=5)).timestamp()),
        "jti": "token-1",
    }
    claims.update(updates)
    return jwt.encode(claims, private_key, algorithm="RS256", headers={"kid": "key-1"})


def test_oidc_invalid_signature_emits_token_provider_failure():
    sink = CaptureSink()
    verifier, _ = _oidc(sink)
    other_key = rsa.generate_private_key(public_exponent=65537, key_size=2048)
    with pytest.raises(AuthenticationError):
        verifier.verify(_token(other_key))  # signed by a key jwks won't match
    reasons = [dims for name, dims in sink.emitted if name == "TokenProviderFailure"]
    assert reasons == [{"reason": "invalid_token"}]


def test_oidc_wrong_client_emits_token_provider_failure():
    sink = CaptureSink()
    verifier, private_key = _oidc(sink)
    with pytest.raises(AuthenticationError):
        verifier.verify(_token(private_key, client_id="attacker"))
    assert ("TokenProviderFailure", {"reason": "client_not_allowed"}) in sink.emitted


def test_oidc_missing_scope_emits_token_provider_failure():
    sink = CaptureSink()
    verifier, private_key = _oidc(sink, required_scopes_all=("applications:write",))
    with pytest.raises(AuthenticationError):
        verifier.verify(_token(private_key))
    assert ("TokenProviderFailure", {"reason": "missing_required_scope"}) in sink.emitted


def test_oidc_successful_verify_emits_bounded_success_metric():
    sink = CaptureSink()
    verifier, private_key = _oidc(sink)
    verifier.verify(_token(private_key))
    assert sink.emitted == [
        (
            "TokenVerificationSuccess",
            {
                "auth_method": "oidc",
                "principal_type": "human",
            },
        )
    ]


# --- gateway interceptor: InterceptorFailure ---------------------------------


class _RaisingAuthorizer:
    def authorize(self, request: AuthorizationRequest):
        del request
        raise RuntimeError("authorizer backend unavailable")


def _gateway_identity() -> IdentityContext:
    gateway_arn = "arn:aws:bedrock-agentcore:us-west-2:123456789012:gateway/gw"
    return IdentityContext(
        agent=AgentIdentity(agent_id="gateway", runtime_arn=gateway_arn),
        workload=WorkloadIdentity(
            workload_id="gateway-role",
            kind=WorkloadKind.AGENTCORE,
            agentcore_workload_arn=gateway_arn,
        ),
    )


def test_interceptor_unexpected_error_emits_interceptor_failure():
    sink = CaptureSink()
    service = IdentityService(
        mode=EnforcementMode.ENFORCE,
        authorizer=_RaisingAuthorizer(),
        metric_sink=sink,
        audit_required=False,
    )
    handler = build_request_interceptor(
        service,
        base_identity=lambda _: _gateway_identity(),
    )
    event = {
        "mcp": {
            "gatewayRequest": {
                "headers": {},
                "body": {"jsonrpc": "2.0", "id": 1, "method": "tools/call", "params": {}},
            }
        }
    }
    # The authorizer raising a non-deny error triggers the fail-closed except path.
    result = handler(event)
    # Fail-closed deny transform is returned AND the failure is observable.
    assert ("InterceptorFailure", {"leg": "request"}) in sink.emitted
    assert result["mcp"]["transformedGatewayResponse"]["statusCode"] == 403


def test_interceptor_authorization_deny_does_not_emit_failure():
    sink = CaptureSink()
    service = IdentityService(
        mode=EnforcementMode.ENFORCE,
        authorizer=_ReasonAuthorizer(DecisionEffect.DENY, "tenant_mismatch"),
        metric_sink=sink,
        audit_required=False,
    )
    handler = build_request_interceptor(
        service,
        base_identity=lambda _: _gateway_identity(),
    )
    event = {
        "mcp": {
            "gatewayRequest": {
                "headers": {},
                "body": {"jsonrpc": "2.0", "id": 1, "method": "tools/call", "params": {}},
            }
        }
    }
    handler(event)
    # An ordinary policy deny is NOT an interceptor fault.
    assert "InterceptorFailure" not in sink.names()
