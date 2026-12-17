from datetime import UTC, datetime, timedelta

import jwt
import pytest
from cryptography.hazmat.primitives.asymmetric import rsa

from agentic_harness.shared.identity import (
    IdentityProviderKind,
    PrincipalIdentity,
    PrincipalType,
    StaticSecurityDomainMapper,
)
from agentic_harness.shared.identity.errors import AuthenticationError
from agentic_harness.shared.identity.oidc import OidcTokenVerifier


class _SigningKey:
    def __init__(self, key):
        self.key = key


class _Jwks:
    def __init__(self, public_key):
        self.public_key = public_key

    def get_signing_key_from_jwt(self, token):
        del token
        return _SigningKey(self.public_key)


class _Audit:
    def __init__(self):
        self.events = []

    def write(self, event):
        self.events.append(event)


class _Metrics:
    def __init__(self):
        self.events = []

    def emit(self, name, value=1, *, dimensions=None):
        self.events.append((name, value, dimensions or {}))


def _verifier(**updates):
    private_key = rsa.generate_private_key(public_exponent=65537, key_size=2048)
    arguments = {
        "discovery_url": "https://issuer.example/.well-known/openid-configuration",
        "allowed_audiences": ("consumer-api",),
        "allowed_clients": ("portal",),
        "allowed_scopes": ("applications:read",),
    }
    arguments.update(updates)
    verifier = OidcTokenVerifier(
        **arguments,
    )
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
        "username": "loan-officer",
        "tenant_id": "tenant-1",
        "iat": int(now.timestamp()),
        "exp": int((now + timedelta(minutes=5)).timestamp()),
        "jti": "token-1",
    }
    claims.update(updates)
    return jwt.encode(claims, private_key, algorithm="RS256", headers={"kid": "key-1"})


def test_oidc_verifier_validates_and_pseudonymizes_human():
    verifier, private_key = _verifier()
    principal = verifier.verify(_token(private_key))
    assert principal.principal_type == PrincipalType.HUMAN
    assert principal.subject_key != "opaque-user"
    assert principal.tenant_id == "tenant-1"
    assert principal.scopes == ("applications:read",)
    assert principal.token_id_hash != "token-1"
    assert principal.identity_provider == IdentityProviderKind.GENERIC_OIDC
    assert principal.authentication_evidence is not None
    assert principal.authentication_evidence.provider_tenant_id == "tenant-1"


def test_oidc_verifier_rejects_provider_tenant_outside_allowlist():
    verifier, private_key = _verifier(allowed_provider_tenants=("tenant-allowed",))

    with pytest.raises(AuthenticationError, match="provider tenant is not allowed"):
        verifier.verify(_token(private_key, tenant_id="tenant-denied"))


def test_security_domain_mapping_replaces_external_tenant_with_host_domain():
    principal = PrincipalIdentity(
        principal_type=PrincipalType.HUMAN,
        subject_key="opaque",
        identity_provider=IdentityProviderKind.ENTRA_ID,
        provider_tenant_id="entra-tenant",
        tenant_id="entra-tenant",
    )
    mapped = StaticSecurityDomainMapper({"entra_id:entra-tenant": "consumer-tenant"}).map_principal(
        principal
    )

    assert mapped.provider_tenant_id == "entra-tenant"
    assert mapped.tenant_id == "consumer-tenant"
    assert mapped.security_domain_id == "consumer-tenant"


def test_oidc_verifier_emits_bounded_success_and_failure_evidence():
    audit = _Audit()
    metrics = _Metrics()
    verifier, private_key = _verifier(audit_sink=audit, metric_sink=metrics)

    token = _token(private_key)
    principal = verifier.verify(token)
    header, payload, signature = token.split(".")
    signature = f"{'A' if signature[0] != 'A' else 'B'}{signature[1:]}"
    with pytest.raises(AuthenticationError):
        verifier.verify(f"{header}.{payload}.{signature}")

    assert [event.outcome for event in audit.events] == ["ALLOW", "DENY"]
    assert audit.events[0].principal_key == principal.subject_key
    assert audit.events[0].resource_key != verifier.discovery_url
    assert token not in repr(audit.events)
    assert [name for name, _, _ in metrics.events] == [
        "TokenVerificationSuccess",
        "TokenProviderFailure",
    ]


def test_oidc_verifier_maps_configured_auth_strength_claim():
    verifier, private_key = _verifier(auth_strength_claim="auth_strength")
    principal = verifier.verify(_token(private_key, auth_strength="mfa"))

    assert principal.auth_strength == "mfa"


def test_oidc_verifier_defaults_non_cognito_subject_to_human():
    verifier, private_key = _verifier()
    principal = verifier.verify(_token(private_key, username=None))
    assert principal.principal_type == PrincipalType.HUMAN


@pytest.mark.parametrize(
    "updates",
    [
        {"principal_type": "service", "username": None},
        {"gty": "client_credentials", "username": None},
    ],
)
def test_oidc_verifier_requires_explicit_signal_for_service(updates):
    verifier, private_key = _verifier()
    principal = verifier.verify(_token(private_key, **updates))
    assert principal.principal_type == PrincipalType.SERVICE


def test_oidc_verifier_supports_explicit_any_and_all_scope_semantics():
    verifier, private_key = _verifier(
        allowed_scopes=(),
        accepted_scopes_any=("applications:read", "applications:write"),
        required_scopes_all=("tenant:access", "profile:read"),
    )
    principal = verifier.verify(
        _token(
            private_key,
            scope="applications:write tenant:access profile:read",
        )
    )
    assert principal.scopes == ("applications:write", "profile:read", "tenant:access")


def test_oidc_verifier_rejects_when_no_any_of_scope_is_present():
    verifier, private_key = _verifier(
        allowed_scopes=(),
        accepted_scopes_any=("applications:write", "applications:approve"),
    )
    with pytest.raises(AuthenticationError, match="no accepted scope"):
        verifier.verify(_token(private_key, scope="applications:read"))


def test_oidc_verifier_rejects_when_any_required_scope_is_missing():
    verifier, private_key = _verifier(
        required_scopes_all=("applications:read", "tenant:access"),
    )
    with pytest.raises(AuthenticationError, match="missing required scopes"):
        verifier.verify(_token(private_key, scope="applications:read"))


def test_oidc_verifier_rejects_ambiguous_scope_configuration():
    with pytest.raises(ValueError, match="allowed_scopes or accepted_scopes_any"):
        OidcTokenVerifier(
            discovery_url="https://issuer.example/.well-known/openid-configuration",
            allowed_audiences=("consumer-api",),
            allowed_scopes=("applications:read",),
            accepted_scopes_any=("applications:write",),
        )


def test_oidc_verifier_supports_injected_discovery_and_jwks_clients():
    private_key = rsa.generate_private_key(public_exponent=65537, key_size=2048)
    discovery_calls = []
    jwks_calls = []

    def load_discovery(url, timeout_seconds):
        discovery_calls.append((url, timeout_seconds))
        return {
            "issuer": "https://issuer.example",
            "jwks_uri": "https://issuer.example/jwks",
        }

    def create_jwks_client(jwks_uri):
        jwks_calls.append(jwks_uri)
        return _Jwks(private_key.public_key())

    verifier = OidcTokenVerifier(
        discovery_url="https://issuer.example/.well-known/openid-configuration",
        allowed_audiences=("consumer-api",),
        allowed_clients=("portal",),
        allowed_scopes=("applications:read",),
        discovery_loader=load_discovery,
        jwks_client_factory=create_jwks_client,
    )

    principal = verifier.verify(_token(private_key))

    assert principal.principal_type == PrincipalType.HUMAN
    assert discovery_calls == [("https://issuer.example/.well-known/openid-configuration", 3.0)]
    assert jwks_calls == ["https://issuer.example/jwks"]


@pytest.mark.parametrize(
    "updates",
    [
        {"principal_type": "robot"},
        {"principal_type": 42},
    ],
)
def test_oidc_verifier_rejects_unsupported_principal_classification(updates):
    verifier, private_key = _verifier()
    with pytest.raises(AuthenticationError, match="principal type"):
        verifier.verify(_token(private_key, **updates))


@pytest.mark.parametrize(
    "updates",
    [
        {"aud": "wrong"},
        {"client_id": "wrong"},
        {"scope": "unapproved"},
        {"token_use": "id"},
    ],
)
def test_oidc_verifier_rejects_wrong_boundary_claims(updates):
    verifier, private_key = _verifier()
    with pytest.raises(AuthenticationError):
        verifier.verify(_token(private_key, **updates))


def _cognito_style_verifier(**updates):
    """Verifier configured like the Cognito access-token path (no aud claim)."""
    private_key = rsa.generate_private_key(public_exponent=65537, key_size=2048)
    arguments = {
        "discovery_url": "https://issuer.example/.well-known/openid-configuration",
        "allowed_audiences": ("portal",),
        "allowed_clients": ("portal",),
        "require_audience": False,
        "accepted_scopes_any": ("consumer-api/applications.read",),
    }
    arguments.update(updates)
    verifier = OidcTokenVerifier(**arguments)
    verifier.__dict__["discovery"] = {
        "issuer": "https://issuer.example",
        "jwks_uri": "https://issuer.example/jwks",
    }
    verifier.__dict__["jwks_client"] = _Jwks(private_key.public_key())
    return verifier, private_key


def _access_token_without_aud(private_key, **updates):
    now = datetime.now(UTC)
    claims = {
        "iss": "https://issuer.example",
        "sub": "2example0client0id00000000",
        "client_id": "portal",
        "scope": "consumer-api/applications.read",
        "token_use": "access",
        "iat": int(now.timestamp()),
        "exp": int((now + timedelta(minutes=5)).timestamp()),
        "jti": "cognito-token-1",
    }
    claims.update(updates)
    return jwt.encode(claims, private_key, algorithm="RS256", headers={"kid": "key-1"})


def test_require_audience_false_accepts_token_without_aud():
    verifier, private_key = _cognito_style_verifier(provider_kind=IdentityProviderKind.COGNITO)
    principal = verifier.verify(
        _access_token_without_aud(
            private_key,
            **{
                "cognito:groups": ["reviewer", "operator"],
                "origin_jti": "refresh-family-1",
            },
        )
    )
    assert principal.client_id == "portal"
    assert principal.scopes == ("consumer-api/applications.read",)
    assert principal.subject_key != "2example0client0id00000000"
    assert principal.identity_provider == IdentityProviderKind.COGNITO
    assert principal.roles == ("operator", "reviewer")
    assert principal.session_id_hash != "refresh-family-1"


@pytest.mark.parametrize(
    ("serialized_groups", "expected_roles"),
    [
        ("[reviewer, operator]", ("operator", "reviewer")),
        ('["reviewer", "operator"]', ("operator", "reviewer")),
        ("reviewer operator", ("operator", "reviewer")),
    ],
)
def test_cognito_roles_normalize_api_gateway_serialized_group_claims(
    serialized_groups,
    expected_roles,
):
    verifier, private_key = _cognito_style_verifier(provider_kind=IdentityProviderKind.COGNITO)
    principal = verifier.verify(
        _access_token_without_aud(
            private_key,
            **{"cognito:groups": serialized_groups},
        )
    )
    assert principal.roles == expected_roles


def test_entra_claims_normalize_immutable_subject_tenant_roles_and_session():
    verifier, private_key = _verifier(
        provider_kind=IdentityProviderKind.ENTRA_ID,
        allowed_scopes=(),
        accepted_scopes_any=("records.read",),
    )
    principal = verifier.verify(
        _token(
            private_key,
            sub="pairwise-subject",
            oid="00000000-0000-0000-0000-000000000001",
            tid="00000000-0000-0000-0000-000000000002",
            tenant_id=None,
            scope=None,
            scp="records.read",
            roles=["Record.Reader"],
            sid="session-1",
            acr="c2",
        )
    )

    assert principal.identity_provider == IdentityProviderKind.ENTRA_ID
    assert principal.provider_tenant_id == "00000000-0000-0000-0000-000000000002"
    assert principal.roles == ("Record.Reader",)
    assert principal.auth_strength == "c2"
    assert principal.session_id_hash != "session-1"


def test_require_audience_false_still_requires_allowed_client():
    verifier, private_key = _cognito_style_verifier()
    with pytest.raises(AuthenticationError):
        verifier.verify(_access_token_without_aud(private_key, client_id="attacker"))


def test_require_audience_false_rejects_token_missing_client_id():
    verifier, private_key = _cognito_style_verifier()
    with pytest.raises(AuthenticationError):
        verifier.verify(_access_token_without_aud(private_key, client_id=None))


def test_require_audience_false_enforces_aud_when_present():
    verifier, private_key = _cognito_style_verifier()
    # A token that DOES carry an unexpected aud must still be rejected.
    with pytest.raises(AuthenticationError):
        verifier.verify(_access_token_without_aud(private_key, aud="some-other-rp"))


def test_require_audience_false_requires_allowed_clients_configured():
    with pytest.raises(ValueError, match="allowed_clients"):
        OidcTokenVerifier(
            discovery_url="https://issuer.example/.well-known/openid-configuration",
            allowed_audiences=("portal",),
            require_audience=False,
        )
