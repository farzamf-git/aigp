"""Native provider shapes and adversarial checks; no provider calls."""

from types import SimpleNamespace

import boto3
import pytest
from botocore.validate import ParamValidator

from agentic_harness.shared.identity.aws.token_vault import (
    Oauth2CredentialProviderManager,
    PrivateKeyJwtConfiguration,
)
from agentic_harness.shared.identity.integrations.agentcore import (
    PrivateKeyJwtConfiguration as NativeConfiguration,
)
from agentic_harness_testing.aws_shapes import shaped

KEY_ARN = "arn:aws:kms:us-east-1:123456789012:key/11111111-2222-3333-4444-555555555555"


@shaped("bedrock-agentcore-control")
class Control:
    """Shape-checked fake AgentCore control client that records credential provider creation."""

    meta = SimpleNamespace(region_name="us-east-1")

    def __init__(self):
        self.calls = []

    def create_oauth2_credential_provider(self, **kwargs):
        self.calls.append(kwargs)
        return {"credentialProviderArn": "arn:credential-provider/example"}


def register(control, **kwargs):
    """Register the example custom OAuth2 provider through `control`."""
    return Oauth2CredentialProviderManager(
        control_client=control, data_client=object()
    ).ensure_custom_provider(
        "example",
        discovery_url="https://issuer.example/.well-known/openid-configuration",
        client_id="registered-client",
        **kwargs,
    )


@pytest.mark.parametrize("algorithm", ["RS256", "PS256", "ES256"])
def test_private_jwt_registration_matches_native_sdk_without_secret(algorithm):
    control = Control()
    headers = {"kid": "registered-key", "x5t#S256": "public-key-thumbprint"}
    configuration = PrivateKeyJwtConfiguration(
        KEY_ARN, algorithm, headers, {"aud": "https://issuer.example/token"}
    )
    headers["kid"] = "changed-by-caller"
    assert NativeConfiguration is PrivateKeyJwtConfiguration
    register(
        control,
        client_authentication_method="PRIVATE_KEY_JWT",
        private_key_jwt=configuration,
        on_behalf_of_grant_type="TOKEN_EXCHANGE",
        actor_token_content="M2M",
        actor_token_scopes=("actor.read",),
    )
    request = control.calls[0]
    native = request["oauth2ProviderConfigInput"]["customOauth2ProviderConfig"]
    assert "clientSecret" not in native
    assert native["privateKeyJwtConfig"]["additionalHeaderClaims"]["kid"] == "registered-key"
    assert native["privateKeyJwtConfig"]["privateKeySource"]["kmsKeySource"]["kmsKeyArn"] == KEY_ARN
    assert native["onBehalfOfTokenExchangeConfig"]["tokenExchangeGrantTypeConfig"] == {
        "actorTokenContent": "M2M",
        "actorTokenScopes": ["actor.read"],
    }
    service = boto3.Session(region_name="us-east-1")._session.get_service_model(
        "bedrock-agentcore-control"
    )
    report = ParamValidator().validate(
        request, service.operation_model("CreateOauth2CredentialProvider").input_shape
    )
    assert not report.has_errors(), report.generate_report()
    with pytest.raises(TypeError):
        configuration.additional_header_claims["kid"] = "mutated"


@pytest.mark.parametrize(
    "kwargs",
    [
        {"client_authentication_method": "PRIVATE_KEY_JWT"},
        {
            "client_authentication_method": "PRIVATE_KEY_JWT",
            "client_secret": "secret",
            "private_key_jwt": PrivateKeyJwtConfiguration(KEY_ARN, "PS256"),
        },
        {
            "client_secret": "secret",
            "private_key_jwt": PrivateKeyJwtConfiguration(KEY_ARN, "PS256"),
        },
        {
            "client_authentication_method": "PRIVATE_KEY_JWT",
            "private_key_jwt": PrivateKeyJwtConfiguration(
                KEY_ARN.replace("us-east-1", "us-west-2"), "PS256"
            ),
        },
        {"client_secret": ""},
    ],
)
def test_incompatible_authentication_is_rejected_before_provider_request(kwargs):
    control = Control()
    with pytest.raises(ValueError):
        register(control, **kwargs)
    assert control.calls == []


@pytest.mark.parametrize(
    "field,claims",
    [
        ("additional_header_claims", {"alg": "PS256"}),
        ("additional_header_claims", {"typ": "JWT"}),
        *[
            ("additional_payload_claims", {key: "override"})
            for key in ("iss", "sub", "jti", "exp", "iat", "nbf")
        ],
        ("additional_header_claims", {"invalid name": "value"}),
        ("additional_payload_claims", {"key": ""}),
        ("additional_payload_claims", {"key": "x" * 2049}),
        ("additional_header_claims", {f"key{i}": "value" for i in range(11)}),
    ],
)
def test_reserved_and_unbounded_claims_fail_locally(field, claims):
    with pytest.raises(ValueError):
        PrivateKeyJwtConfiguration(KEY_ARN, "PS256", **{field: claims})


@pytest.mark.parametrize(
    "arn,algorithm",
    [
        ("alias/example", "PS256"),
        (KEY_ARN.replace(":key/", ":alias/"), "PS256"),
        (KEY_ARN, "HS256"),
    ],
)
def test_key_reference_and_algorithm_require_native_supported_values(arn, algorithm):
    with pytest.raises(ValueError):
        PrivateKeyJwtConfiguration(arn, algorithm)


def test_same_region_cross_account_key_is_supported_and_unknown_region_rejected():
    config = PrivateKeyJwtConfiguration(KEY_ARN.replace("123456789012", "999999999999"), "PS256")
    config.validate_region("us-east-1")
    with pytest.raises(ValueError):
        config.validate_region(None)


@shaped("kms")
class Kms:
    """Shape-checked fake KMS client that describes one signing key."""

    def __init__(self, **overrides):
        self.calls = []
        self.metadata = {
            "Arn": KEY_ARN,
            "Enabled": True,
            "KeyState": "Enabled",
            "KeyUsage": "SIGN_VERIFY",
            "KeySpec": "RSA_2048",
            "SigningAlgorithms": ["RSASSA_PSS_SHA_256"],
            **overrides,
        }

    def describe_key(self, **kwargs):
        self.calls.append(kwargs)
        return {"KeyMetadata": self.metadata}


def test_kms_metadata_read_is_exact_and_does_not_claim_policy_or_live_certification():
    kms = Kms()
    result = PrivateKeyJwtConfiguration(KEY_ARN, "PS256").inspect_kms_key(
        kms, region="us-east-1", provider_invoked=False
    )
    assert kms.calls == [{"KeyId": KEY_ARN}]
    assert result["policy_readiness_verified"] is False
    assert result["provider_invoked"] is False


@pytest.mark.parametrize(
    "override",
    [
        {"KeyUsage": "ENCRYPT_DECRYPT"},
        {"KeyState": "Disabled"},
        {"Enabled": False},
        {"KeySpec": "ECC_NIST_P256"},
        {"SigningAlgorithms": []},
        {"Arn": KEY_ARN + "-other"},
    ],
)
def test_incompatible_kms_metadata_is_rejected(override):
    with pytest.raises(ValueError, match="metadata"):
        PrivateKeyJwtConfiguration(KEY_ARN, "PS256").inspect_kms_key(
            Kms(**override), region="us-east-1", provider_invoked=False
        )


def test_client_secret_registration_remains_compatible():
    control = Control()
    register(control, client_secret="existing-secret")
    config = control.calls[0]["oauth2ProviderConfigInput"]["customOauth2ProviderConfig"]
    assert config["clientSecret"] == "existing-secret"
    assert "privateKeyJwtConfig" not in config


@pytest.mark.parametrize("mismatch", [False, True])
def test_existing_provider_name_cannot_silently_reuse_another_signing_configuration(mismatch):
    configuration = PrivateKeyJwtConfiguration(KEY_ARN, "PS256")

    class Conflict(Exception):
        response = {"Error": {"Code": "ConflictException"}}

    @shaped("bedrock-agentcore-control")
    class Existing(Control):
        def create_oauth2_credential_provider(self, **kwargs):
            self.calls.append(kwargs)
            raise Conflict()

        def get_oauth2_credential_provider(self, **kwargs):
            return {
                "credentialProviderArn": "existing-provider",
                "credentialProviderVendor": "CustomOauth2",
                "oauth2ProviderConfigOutput": {
                    "customOauth2ProviderConfig": {
                        "clientId": "registered-client",
                        "clientAuthenticationMethod": "PRIVATE_KEY_JWT",
                        "privateKeyJwtConfig": {
                            **configuration.to_aws(),
                            "signingAlgorithm": "RS256" if mismatch else "PS256",
                        },
                    }
                },
            }

    control = Existing()
    if mismatch:
        with pytest.raises(ValueError, match="differs from selected"):
            register(
                control,
                client_authentication_method="PRIVATE_KEY_JWT",
                private_key_jwt=configuration,
            )
    else:
        assert (
            register(
                control,
                client_authentication_method="PRIVATE_KEY_JWT",
                private_key_jwt=configuration,
            )
            == "existing-provider"
        )
