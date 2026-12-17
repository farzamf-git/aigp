"""Hosted directory through the real scoped verifier; no AWS calls or secrets."""

from __future__ import annotations

import hashlib
import io
from copy import deepcopy
from datetime import UTC, datetime, timedelta

import boto3
import pytest

from aigp_console_api.control_configuration_contracts import (
    IdentityConfiguration,
    IdentityDirectoryGroup,
)
from aigp_console_api.onboarding.canonical import parse_finite_json
from aigp_console_api.onboarding_contracts import canonical_bytes, content_digest
from aigp_console_api.providers.aws import coordination_read_verifier as verifier
from aigp_console_api.providers.aws.identity_directory import CognitoIdentityDirectory

ACCOUNT = "123456789012"
REGION = "us-west-2"
POOL_ID = "us-west-2_controlled"
ISSUER = f"https://cognito-idp.{REGION}.amazonaws.com/{POOL_ID}"
APP = "application:reference"
CLIENT = "approvedpublicclient"
FUNCTION = f"arn:aws:lambda:{REGION}:{ACCOUNT}:function:approved-directory-verifier:7"


class HostedDirectoryFixture:
    def __init__(self, monkeypatch, *, mode="approved"):
        self.mode = mode
        self.api_calls = []
        self.credential_read_attempts = []
        self.native_client_calls = []
        self.inventory_calls = []
        self.lambda_calls = []
        self.lambda_replies = []
        self.factories = []
        selected = verifier.directory_client_pin(ISSUER, CLIENT, ACCOUNT)
        self.inventory = verifier.NativeReadInventory.create((
            {"scope_ref": APP, "pin": selected},
        ))
        raw = canonical_bytes(self.inventory)
        self.native_view = {
            "UserPoolClient": {
                "UserPoolId": POOL_ID, "ClientId": CLIENT, "ClientName": "Owned public Console",
                "CallbackURLs": ["https://owned.invalid/callback"],
                "LogoutURLs": ["https://owned.invalid/"],
                "AllowedOAuthFlows": ["code"], "AllowedOAuthScopes": ["openid", "shared/read"],
                "SupportedIdentityProviders": ["Enterprise"], "AllowedOAuthFlowsUserPoolClient": True,
                "PreventUserExistenceErrors": "ENABLED", "EnableTokenRevocation": True,
                "RefreshTokenRotation": {
                    "Feature": "ENABLED", "RetryGracePeriodSeconds": 5,
                    "NativeSecret": "nested-secret-must-never-escape",
                },
                "AccessTokenValidity": 5, "IdTokenValidity": 5, "RefreshTokenValidity": 1,
                "ClientSecret": "client-secret-must-never-escape",
                "AnalyticsConfiguration": {"NativeUnknown": "must-never-escape"},
            },
        }
        variables = {
            "AIGP_CONSOLE_ACCOUNT_ID": ACCOUNT,
            "AIGP_CONSOLE_NATIVE_READ_VERIFIER_ARN": FUNCTION,
            "AIGP_CONSOLE_NATIVE_READ_INVENTORY_DIGEST": self.inventory.inventory_digest,
            "AIGP_NATIVE_READ_ACCOUNT_ID": ACCOUNT, "AIGP_NATIVE_READ_REGION": REGION,
            "AIGP_NATIVE_READ_INVENTORY_BUCKET": "controlled-owned-inventory",
            "AIGP_NATIVE_READ_INVENTORY_KEY": "approved-platform/native-read/controlled.json",
            "AIGP_NATIVE_READ_INVENTORY_VERSION": "exact-controlled-version",
            "AIGP_NATIVE_READ_INVENTORY_SHA256": hashlib.sha256(raw).hexdigest(),
        }
        for key, value in variables.items():
            monkeypatch.setenv(key, value)
        if mode == "missing-binding":
            monkeypatch.delenv("AIGP_CONSOLE_NATIVE_READ_VERIFIER_ARN")
        elif mode == "missing-inventory":
            monkeypatch.delenv("AIGP_CONSOLE_NATIVE_READ_INVENTORY_DIGEST")
        elif mode == "foreign-function":
            monkeypatch.setenv("AIGP_CONSOLE_NATIVE_READ_VERIFIER_ARN",
                              FUNCTION.replace(ACCOUNT, "999999999999"))
        fixture = self

        class ApiDirectoryClient:
            def describe_user_pool(self, **arguments):
                assert arguments == {"UserPoolId": POOL_ID}
                fixture.api_calls.append(("describe_user_pool", arguments))
                return {"UserPool": {
                    "Id": POOL_ID, "Name": "Owned assigned pool", "MfaConfiguration": "OPTIONAL",
                }}

            def describe_user_pool_client(self, **arguments):
                fixture.credential_read_attempts.append(arguments)
                raise AssertionError("The deployed API has no machine-client secret-read permission")

            def list_identity_providers(self, **arguments):
                assert arguments == {"UserPoolId": POOL_ID, "MaxResults": 60}
                fixture.api_calls.append(("list_identity_providers", arguments))
                return {"Providers": [{
                    "ProviderName": "Enterprise", "ProviderType": "OIDC",
                    "ProviderDetails": {"client_secret": "external-provider-secret"},
                }]}

            def list_users_in_group(self, **arguments):
                assert arguments == {"UserPoolId": POOL_ID, "GroupName": "owned-viewers", "Limit": 60}
                fixture.api_calls.append(("list_users_in_group", arguments))
                return {"Users": [{"Username": "controlled-viewer", "Enabled": True,
                                  "UserStatus": "CONFIRMED"}]}

        class CredentialVerifierClient:
            def describe_user_pool_client(self, **arguments):
                assert arguments == {"UserPoolId": POOL_ID, "ClientId": CLIENT}
                fixture.native_client_calls.append(arguments)
                if mode == "provider-failure":
                    raise ValueError("raw native exception containing a client secret")
                return deepcopy(fixture.native_view)

        class InventoryClient:
            def get_object(self, **arguments):
                assert arguments == {
                    "Bucket": variables["AIGP_NATIVE_READ_INVENTORY_BUCKET"],
                    "Key": variables["AIGP_NATIVE_READ_INVENTORY_KEY"],
                    "VersionId": variables["AIGP_NATIVE_READ_INVENTORY_VERSION"],
                    "ExpectedBucketOwner": ACCOUNT,
                }
                fixture.inventory_calls.append(arguments)
                return {"VersionId": arguments["VersionId"], "Body": io.BytesIO(raw)}

        class FixedInvoker:
            def invoke(self, **arguments):
                assert arguments["FunctionName"] == FUNCTION
                assert arguments["InvocationType"] == "RequestResponse"
                assert set(arguments) == {"FunctionName", "InvocationType", "Payload"}
                event = parse_finite_json(arguments["Payload"], maximum_bytes=4096)
                fixture.lambda_calls.append(event)
                reply = verifier.lambda_handler(event, None)
                if mode == "wrong-protocol":
                    reply["protocol"] = verifier.PROTOCOL
                elif mode == "wrong-scope":
                    reply["scope_ref"] = "application:foreign"
                elif mode == "stale":
                    reply["observed_at"] = (datetime.now(UTC) - timedelta(minutes=2)).isoformat()
                    reply["expires_at"] = (datetime.now(UTC) - timedelta(minutes=1)).isoformat()
                elif mode == "unsafe-reply":
                    reply["configuration"]["ClientSecret"] = "must-never-cross-api"
                fixture.lambda_replies.append(reply)
                return {"StatusCode": 200, "ExecutedVersion": "8" if mode == "wrong-version" else "7",
                        "Payload": io.BytesIO(canonical_bytes(reply))}

        self.api_client = ApiDirectoryClient()
        self.invoker = FixedInvoker()

        def api_factory(service, *, region_name, config):
            assert region_name == REGION and service in {"cognito-idp", "lambda"}
            fixture.factories.append((service, config.read_timeout))
            return fixture.api_client if service == "cognito-idp" else fixture.invoker

        def verifier_factory(service, region):
            assert region == REGION and service in {"s3", "cognito-idp"}
            return InventoryClient() if service == "s3" else CredentialVerifierClient()

        monkeypatch.setattr(boto3, "client", api_factory)
        monkeypatch.setattr(verifier, "_client", verifier_factory)
        # This is the actual hosted uninjected API path, with no direct-client fallback.
        self.provider = CognitoIdentityDirectory()

    def configuration(self, *, client_id=CLIENT, application=APP):
        return IdentityConfiguration(
            provider_kind="cognito", issuer=ISSUER, client_ids=(client_id,),
            scope_claim="aigp:scope_refs", directory_status="not-configured",
            directory_reason="Controlled hosted integration", source="local-controlled",
            groups=(IdentityDirectoryGroup(
                group_ref="owned-viewers", actions=("control:read",), scope_refs=(application,),
            ),),
        )


def test_hosted_directory_uses_real_pinned_verifier_and_keeps_group_and_client_metadata(monkeypatch):
    f = HostedDirectoryFixture(monkeypatch)
    result = f.provider.query(application_ref=APP, configuration=f.configuration())
    assert result.directory_status == "available"
    assert result.client_configurations[0]["ClientName"] == "Owned public Console"
    assert result.client_configurations[0]["RefreshTokenRotation"] == {
        "Feature": "ENABLED", "RetryGracePeriodSeconds": 5}
    assert result.identity_providers == ({"ProviderName": "Enterprise", "ProviderType": "OIDC"},)
    assert result.groups[0].users[0].user_ref == "controlled-viewer"
    assert len(f.lambda_calls) == len(f.inventory_calls) == len(f.native_client_calls) == 1
    selected = verifier.directory_client_pin(ISSUER, CLIENT, ACCOUNT)
    assert f.lambda_calls[0] == {
        "protocol": verifier.DIRECTORY_PROTOCOL, "scope_ref": APP, "pin_ref": selected.ref,
        "pin_digest": content_digest(selected), "inventory_digest": f.inventory.inventory_digest,
    }
    assert f.factories == [("cognito-idp", 3), ("lambda", 20)]
    assert not f.credential_read_attempts
    raw = canonical_bytes(result).decode().lower()
    assert all(value not in raw for value in ("secret", "nativeunknown", "analyticsconfiguration"))
    assert all("secret" not in canonical_bytes(reply).decode().lower() for reply in f.lambda_replies)


@pytest.mark.parametrize("mode", ["missing-binding", "missing-inventory", "foreign-function"])
def test_hosted_directory_missing_or_foreign_delegate_never_falls_back_to_secret_reads(monkeypatch, mode):
    f = HostedDirectoryFixture(monkeypatch, mode=mode)
    with pytest.raises(ValueError):
        f.provider.query(application_ref=APP, configuration=f.configuration())
    assert not f.lambda_calls and not f.native_client_calls
    assert not f.credential_read_attempts
    assert f.factories == [("cognito-idp", 3)]


@pytest.mark.parametrize("selector", ["client", "application"])
def test_hosted_directory_client_configuration_cannot_select_clients_outside_scoped_inventory(
    monkeypatch, selector,
):
    f = HostedDirectoryFixture(monkeypatch)
    application = APP if selector == "client" else "application:foreign"
    configuration = f.configuration(
        client_id="foreignclient" if selector == "client" else CLIENT,
        application=application,
    )
    with pytest.raises(ValueError, match="Native identity directory verification unavailable"):
        f.provider.query(application_ref=application, configuration=configuration)
    assert len(f.lambda_calls) == 1
    assert not f.native_client_calls and not f.credential_read_attempts


@pytest.mark.parametrize("mode", [
    "wrong-protocol", "wrong-scope", "wrong-version", "stale", "unsafe-reply", "provider-failure",
])
def test_hosted_directory_rejects_unbound_stale_or_secret_bearing_reply_without_fallback(monkeypatch, mode):
    f = HostedDirectoryFixture(monkeypatch, mode=mode)
    with pytest.raises(ValueError) as error:
        f.provider.query(application_ref=APP, configuration=f.configuration())
    assert str(error.value) == "Native identity directory verification unavailable"
    assert not f.credential_read_attempts
    assert len(f.lambda_calls) == 1
    assert len(f.api_calls) == 1  # Failed metadata never continues into group/provider reads.
