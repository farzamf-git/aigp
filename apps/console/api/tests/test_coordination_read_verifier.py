"""Controlled dedicated verifier transcripts; no AWS calls or credentials."""

from __future__ import annotations

import hashlib
import io
from copy import deepcopy
from datetime import UTC, datetime, timedelta

import pytest
from pydantic import ValidationError

from apps.console.api.tests.aws_shapes import shaped
from aigp_console_api.onboarding_contracts import canonical_bytes, content_digest
from aigp_console_api.providers.aws import coordination_read_verifier as module
from aigp_console_api.providers.aws.coordination_owner import (
    NativeCoordinationReadPin,
    native_read_projection,
)
from aigp_console_api.providers.aws.coordination_read_verifier import (
    DIRECTORY_PROTOCOL,
    PROTOCOL,
    DirectoryReadProof,
    DirectoryReadRequest,
    LambdaNativeReadDelegate,
    NativeReadInventory,
    NativeReadProof,
    NativeReadRequest,
    NativeReadUnavailable,
    NativeReadVerifierBinding,
    SafeCognitoClientConfiguration,
    directory_client_pin,
    load_native_read_inventory,
    verify_directory_read,
    verify_native_read,
)

ACCOUNT = "123456789012"
REGION = "us-west-2"
POOL = f"arn:aws:cognito-idp:{REGION}:{ACCOUNT}:userpool/us-west-2_controlled"
FUNCTION = f"arn:aws:lambda:{REGION}:{ACCOUNT}:function:owned-read-verifier:7"
SCOPE = "application-environment:first-production"
SECOND_SCOPE = "application-environment:second-validation"
NOW = datetime(2026, 10, 25, 18, 0, tzinfo=UTC)


def pin(client_id="controlledclient1", **changes):
    return NativeCoordinationReadPin.model_validate({
        "ref": "native:machine-client", "kind": "cognito-client",
        "purpose": "workload-identity", "resource_arn": POOL, "client_id": client_id,
        **changes,
    })


def inventory():
    return NativeReadInventory.create((
        {"scope_ref": SCOPE, "pin": pin()},
        {"scope_ref": SECOND_SCOPE, "pin": pin("controlledclient2")},
    ))


@shaped("cognito-idp")
class Cognito:
    def __init__(self):
        self.calls = []
        self.views = {
            client: {"UserPoolClient": {
                "UserPoolId": "us-west-2_controlled", "ClientId": client,
                "AllowedOAuthFlows": ["client_credentials"],
                "AllowedOAuthScopes": ["shared/read"],
                "AllowedOAuthFlowsUserPoolClient": True,
                "SupportedIdentityProviders": ["COGNITO"], "ExplicitAuthFlows": [],
                "ClientSecret": "controlled-secret-must-never-leave-verifier",
            }} for client in ("controlledclient1", "controlledclient2")
        }

    def describe_user_pool_client(self, **arguments):
        assert arguments["UserPoolId"] == "us-west-2_controlled"
        assert set(arguments) == {"UserPoolId", "ClientId"}
        self.calls.append(arguments)
        return deepcopy(self.views[arguments["ClientId"]])


def request(source=None, client=None, *, scope=SCOPE):
    source, client = source or inventory(), client or Cognito()
    entry = next(row for row in source.entries if row.scope_ref == scope)
    return NativeReadRequest(
        protocol=PROTOCOL, scope_ref=scope, pin_ref=entry.pin.ref,
        pin_digest=content_digest(entry.pin),
        inventory_digest=source.inventory_digest,
        expected_digest=content_digest(native_read_projection(
            entry.pin, client.views[entry.pin.client_id])),
    )


def proof(source=None, client=None):
    source, client = source or inventory(), client or Cognito()
    return verify_native_read(
        request(source, client).model_dump(mode="json"), source, client, clock=lambda: NOW)


def env(source=None):
    raw = canonical_bytes(source or inventory())
    return {
        "AIGP_NATIVE_READ_ACCOUNT_ID": ACCOUNT, "AIGP_NATIVE_READ_REGION": REGION,
        "AIGP_NATIVE_READ_INVENTORY_BUCKET": "owned-native-inventory",
        "AIGP_NATIVE_READ_INVENTORY_KEY": "approved-platform/native-read-inventory/immutable.json",
        "AIGP_NATIVE_READ_INVENTORY_VERSION": "owned-version-123",
        "AIGP_NATIVE_READ_INVENTORY_SHA256": hashlib.sha256(raw).hexdigest(),
    }, raw


@shaped("s3")
class S3:
    def __init__(self, variables, raw):
        self.variables, self.raw, self.calls = variables, raw, []
        self.version = variables["AIGP_NATIVE_READ_INVENTORY_VERSION"]

    def get_object(self, **arguments):
        assert arguments == {
            "Bucket": self.variables["AIGP_NATIVE_READ_INVENTORY_BUCKET"],
            "Key": self.variables["AIGP_NATIVE_READ_INVENTORY_KEY"],
            "VersionId": self.variables["AIGP_NATIVE_READ_INVENTORY_VERSION"],
            "ExpectedBucketOwner": ACCOUNT,
        }
        self.calls.append(arguments)
        return {"VersionId": self.version, "Body": io.BytesIO(self.raw)}


class Lambda:
    def __init__(self, response):
        self.response, self.calls = response, []
        self.status, self.version, self.error = 200, "7", None

    def invoke(self, **arguments):
        assert arguments["FunctionName"] == FUNCTION
        assert arguments["InvocationType"] == "RequestResponse"
        assert set(arguments) == {"FunctionName", "InvocationType", "Payload"}
        self.calls.append(arguments)
        return {
            "StatusCode": self.status, "ExecutedVersion": self.version,
            "Payload": io.BytesIO(self.response),
            **({"FunctionError": self.error} if self.error is not None else {}),
        }


def delegate(client, source=None, *, now=NOW):
    return LambdaNativeReadDelegate(
        NativeReadVerifierBinding(function_arn=FUNCTION,
                                  inventory_digest=(source or inventory()).inventory_digest),
        client, clock=lambda: now)


def test_two_application_selectors_use_only_inventory_bound_physical_clients():
    source, client = inventory(), Cognito()
    for scope in (SCOPE, SECOND_SCOPE):
        result = verify_native_read(request(source, client, scope=scope).model_dump(mode="json"),
                                    source, client, clock=lambda: NOW)
        assert set(result.model_dump()) == {
            "protocol", "scope_ref", "pin_ref", "pin_digest", "inventory_digest",
            "observed_at", "expires_at", "digest"}
        assert result.scope_ref == scope
        assert result.expires_at - result.observed_at == timedelta(seconds=1200)
        assert "secret" not in canonical_bytes(result).decode()
    assert [row["ClientId"] for row in client.calls] == ["controlledclient1", "controlledclient2"]


@pytest.mark.parametrize("change", [
    {"scope_ref": "application-environment:foreign"},
    {"pin_ref": "native:unapproved"},
    {"pin_digest": "sha256:" + "a" * 64},
    {"inventory_digest": "sha256:" + "a" * 64},
    {"resource_arn": POOL}, {"client_id": "controlledclient2"},
    {"provider_endpoint": "https://caller.invalid"}, {"protocol": "unknown"},
])
def test_event_cannot_choose_native_resources_or_escape_approved_scope(change):
    source, client = inventory(), Cognito()
    values = {**request(source, client).model_dump(mode="json"), **change}
    with pytest.raises((ValueError, ValidationError)):
        verify_native_read(values, source, client)
    assert client.calls == []


@pytest.mark.parametrize("field", ["protocol", "pin_digest"])
def test_missing_protocol_or_physical_selector_digest_is_not_an_implicit_request(field):
    values = request().model_dump(mode="json")
    values.pop(field)
    with pytest.raises(ValidationError):
        NativeReadRequest.model_validate(values)


def test_same_scope_and_pin_reference_cannot_substitute_another_physical_client_before_read():
    original, client = inventory(), Cognito()
    selected = request(original, client).model_dump(mode="json")
    entries = original.model_dump(mode="json")["entries"]
    entries[0]["pin"]["client_id"] = "controlledclient2"
    replaced = NativeReadInventory.create(entries)
    selected["inventory_digest"] = replaced.inventory_digest
    # Even a correct expected fingerprint of the substituted client does not
    # replace the separately approved full pin identity.
    selected["expected_digest"] = content_digest(native_read_projection(
        replaced.entries[0].pin, client.views["controlledclient2"]))
    with pytest.raises(ValueError, match="physical read selector"):
        verify_native_read(selected, replaced, client)
    assert client.calls == []


def test_native_secret_is_excluded_from_digest_but_security_configuration_changes_are_not():
    source, client = inventory(), Cognito()
    values = request(source, client).model_dump(mode="json")
    client.views["controlledclient1"]["UserPoolClient"]["ClientSecret"] = "another-controlled-secret"
    result = verify_native_read(values, source, client, clock=lambda: NOW)
    assert result.digest == values["expected_digest"]
    client.views["controlledclient1"]["UserPoolClient"]["AllowedOAuthScopes"] = ["unapproved/read"]
    with pytest.raises(ValueError):
        verify_native_read(values, source, client)


@pytest.mark.parametrize("field,value", [("ClientId", "another"), ("UserPoolId", "us-west-2_another")])
def test_native_identity_response_must_match_exact_approved_request(field, value):
    source, client = inventory(), Cognito()
    values = request(source, client).model_dump(mode="json")
    client.views["controlledclient1"]["UserPoolClient"][field] = value
    with pytest.raises(ValueError):
        verify_native_read(values, source, client)


def test_inventory_refuses_duplicate_scoped_keys_and_non_cognito_operations():
    entry = inventory().entries[0]
    with pytest.raises(ValidationError):
        NativeReadInventory.create((entry, entry))
    with pytest.raises(ValidationError):
        NativeReadInventory.create(({
            "scope_ref": SCOPE, "pin": {
                "ref": "native:tool", "kind": "lambda", "purpose": "tool-runtime",
                "resource_arn": f"arn:aws:lambda:{REGION}:{ACCOUNT}:function:tool",
            },
        },))


def test_inventory_contains_no_function_version_or_expected_environment_hash_cycle():
    source = inventory()
    raw = canonical_bytes(source)
    assert source.inventory_digest == content_digest(source.content())
    assert FUNCTION.encode() not in raw
    assert b"configuration_digest" not in raw and b"environment_digest" not in raw
    assert NativeReadInventory.model_validate_json(raw) == source
    changed = source.model_dump(mode="json")
    changed["entries"][0]["pin"]["client_id"] = "different"
    with pytest.raises(ValidationError):
        NativeReadInventory.model_validate(changed)


def test_inventory_loader_uses_only_exact_immutable_version_hash_account_and_namespace():
    variables, raw = env()
    source = inventory()
    reader = S3(variables, raw)
    assert load_native_read_inventory(environ=variables, s3_client=reader) == (source, REGION)
    assert len(reader.calls) == 1
    assert variables["AIGP_NATIVE_READ_INVENTORY_SHA256"] != source.inventory_digest[7:]


@pytest.mark.parametrize("field,value", [
    ("AIGP_NATIVE_READ_INVENTORY_VERSION", "null"),
    ("AIGP_NATIVE_READ_INVENTORY_VERSION", ""),
    ("AIGP_NATIVE_READ_INVENTORY_VERSION", "version\n"),
    ("AIGP_NATIVE_READ_INVENTORY_KEY", "unapproved/inventory.json"),
    ("AIGP_NATIVE_READ_INVENTORY_KEY", "approved-platform/../inventory.json"),
    ("AIGP_NATIVE_READ_INVENTORY_KEY", "approved-platform//inventory.json"),
    ("AIGP_NATIVE_READ_INVENTORY_SHA256", "invalid"),
    ("AIGP_NATIVE_READ_ACCOUNT_ID", "wrong"),
])
def test_inventory_binding_fails_closed_before_s3_without_exact_reviewed_fields(field, value):
    variables, raw = env()
    variables[field] = value
    reader = S3(variables, raw)
    with pytest.raises(ValueError):
        load_native_read_inventory(environ=variables, s3_client=reader)
    assert reader.calls == []


@pytest.mark.parametrize("change", ["bytes", "version", "oversized", "foreign-account", "foreign-region"])
def test_immutable_inventory_readback_rejects_tamper_or_foreign_native_coordinates(change):
    source = inventory()
    if change in {"foreign-account", "foreign-region"}:
        changed = source.model_dump(mode="json")["entries"]
        changed[0]["pin"]["resource_arn"] = POOL.replace(
            ACCOUNT if change == "foreign-account" else REGION,
            "999999999999" if change == "foreign-account" else "eu-west-1", 1)
        source = NativeReadInventory.create(changed)
    variables, raw = env(source)
    reader = S3(variables, raw)
    if change == "bytes":
        reader.raw += b" "
    elif change == "version":
        reader.version = "another-version"
    elif change == "oversized":
        reader.raw = b" " * (module.MAX_INVENTORY_BYTES + 1)
    with pytest.raises(ValueError):
        load_native_read_inventory(environ=variables, s3_client=reader)


def test_delegate_invokes_only_qualified_version_and_validates_closed_exact_fresh_proof():
    source = inventory()
    returned = proof(source)
    client = Lambda(canonical_bytes(returned))
    target = delegate(client, source)
    assert target.verify(SCOPE, returned.pin_ref, returned.digest,
                         pin_digest=returned.pin_digest) == returned.digest
    request_json = NativeReadRequest.model_validate_json(client.calls[0]["Payload"])
    assert request_json.scope_ref == SCOPE and request_json.inventory_digest == source.inventory_digest
    assert "resource_arn" not in request_json.model_dump()


@pytest.mark.parametrize("suffix", ["", ":$LATEST", ":alias", ":0", ":*", ":1\n"])
def test_delegate_binding_rejects_unqualified_alias_and_wildcard_invocations(suffix):
    with pytest.raises(ValidationError):
        NativeReadVerifierBinding(function_arn=FUNCTION.rsplit(":", 1)[0] + suffix,
                                  inventory_digest=inventory().inventory_digest)


@pytest.mark.parametrize("change", [
    {"scope_ref": SECOND_SCOPE}, {"pin_ref": "native:other"},
    {"pin_digest": "sha256:" + "e" * 64},
    {"inventory_digest": "sha256:" + "e" * 64},
    {"digest": "sha256:" + "e" * 64},
    {"ClientSecret": "must-never-cross-api"}, {"protocol": "wrong"},
    {"observed_at": (NOW + timedelta(seconds=1)).isoformat()},
    {"expires_at": NOW.isoformat()},
    {"expires_at": (NOW + timedelta(seconds=1200, microseconds=1)).isoformat()},
])
def test_delegate_refuses_wrong_echo_excess_fields_stale_future_or_extended_proof(change):
    original = proof()
    values = {**original.model_dump(mode="json"), **change}
    client = Lambda(canonical_bytes(values))
    with pytest.raises(ValueError, match="Native workload identity verification unavailable"):
        delegate(client).verify(SCOPE, original.pin_ref, original.digest, pin_digest=original.pin_digest)


@pytest.mark.parametrize("change", [
    "version", "function-error", "status", "oversized", "missing-protocol", "missing-pin-digest", "failure",
])
def test_delegate_rejects_failed_or_unbound_function_result_without_raw_error_details(change):
    original = proof()
    client = Lambda(canonical_bytes(original))
    if change == "version":
        client.version = "8"
    elif change == "function-error":
        client.error = "Unhandled"
    elif change == "status":
        client.status = 202
    elif change == "oversized":
        client.response = b"x" * (module.MAX_REPLY_BYTES + 1)
    elif change in {"missing-protocol", "missing-pin-digest"}:
        values = original.model_dump(mode="json")
        values.pop("protocol" if change == "missing-protocol" else "pin_digest")
        client.response = canonical_bytes(values)
    else:
        client.response = canonical_bytes(NativeReadUnavailable())
    with pytest.raises(ValueError) as error:
        delegate(client).verify(SCOPE, original.pin_ref, original.digest, pin_digest=original.pin_digest)
    assert str(error.value) == "Native workload identity verification unavailable"


def test_handler_returns_only_digest_proof_and_constant_failures(monkeypatch):
    source, client = inventory(), Cognito()
    monkeypatch.setattr(module, "load_native_read_inventory", lambda: (source, REGION))
    monkeypatch.setattr(module, "_client", lambda service, region: client)
    result = module.lambda_handler(request(source, client).model_dump(mode="json"), None)
    assert NativeReadProof.model_validate(result).digest == request(source, client).expected_digest
    assert "secret" not in canonical_bytes(result).decode()

    def native_failure(**_arguments):
        raise ValueError("raw-credential-bearing-provider-error")

    client.describe_user_pool_client = native_failure
    failure = module.lambda_handler(request(source, client).model_dump(mode="json"), None)
    assert failure == {"protocol": PROTOCOL, "error_code": "native_read_unavailable"}
    assert "credential" not in canonical_bytes(failure).decode()


def test_handler_rejects_event_locations_before_loading_any_inventory(monkeypatch):
    def forbidden_load():
        raise AssertionError("An invalid event must not select or load an inventory")

    monkeypatch.setattr(module, "load_native_read_inventory", forbidden_load)
    result = module.lambda_handler({
        **request().model_dump(mode="json"), "bucket": "caller-selected",
    }, None)
    assert result == {"protocol": PROTOCOL, "error_code": "native_read_unavailable"}


def directory_request(source=None, *, scope=SCOPE):
    selected = next(row for row in (source or inventory()).entries if row.scope_ref == scope)
    return DirectoryReadRequest(
        protocol=DIRECTORY_PROTOCOL, scope_ref=scope, pin_ref=selected.pin.ref,
        pin_digest=content_digest(selected.pin), inventory_digest=(source or inventory()).inventory_digest,
    )


def directory_client():
    client = Cognito()
    client.views["controlledclient1"]["UserPoolClient"].update({
        "ClientName": "Approved public Console client",
        "CallbackURLs": ["https://owned.invalid/callback"],
        "LogoutURLs": ["https://owned.invalid/"],
        "PreventUserExistenceErrors": "ENABLED",
        "EnableTokenRevocation": True,
        "RefreshTokenRotation": {
            "Feature": "ENABLED", "RetryGracePeriodSeconds": 10,
            "FutureSecret": "nested-secret-must-never-escape",
        },
        "AccessTokenValidity": 5, "IdTokenValidity": 5, "RefreshTokenValidity": 1,
        "AnalyticsConfiguration": {"UserDataShared": True},
        "CreatedAt": "native-only", "ClientSecret": "directory-secret-must-never-escape",
    })
    return client


def directory_proof(source=None, client=None):
    return verify_directory_read(
        directory_request(source).model_dump(mode="json"),
        source or inventory(), client or directory_client(), clock=lambda: NOW)


def test_directory_projection_preserves_only_allowlisted_fields_and_never_nested_or_client_secrets():
    source, client = inventory(), directory_client()
    result = directory_proof(source, client)
    values = result.configuration.model_dump(mode="json", exclude_none=True)
    assert set(values) == set(SafeCognitoClientConfiguration.model_fields)
    assert values["ClientName"] == "Approved public Console client"
    assert values["RefreshTokenRotation"] == {"Feature": "ENABLED", "RetryGracePeriodSeconds": 10}
    assert values["CallbackURLs"] == ["https://owned.invalid/callback"]
    assert result.expires_at - result.observed_at == timedelta(seconds=60)
    assert "secret" not in canonical_bytes(result).decode().lower()
    assert "AnalyticsConfiguration" not in canonical_bytes(result).decode()
    second = verify_directory_read(
        directory_request(source, scope=SECOND_SCOPE).model_dump(mode="json"),
        source, client, clock=lambda: NOW)
    assert second.configuration.ClientId == "controlledclient2"
    assert second.scope_ref == SECOND_SCOPE


@pytest.mark.parametrize("change", [
    {"scope_ref": "application-environment:foreign"},
    {"pin_ref": "native:foreign"}, {"pin_digest": "sha256:" + "a" * 64},
    {"inventory_digest": "sha256:" + "a" * 64},
    {"resource_arn": POOL}, {"client_id": "controlledclient2"},
    {"expected_digest": "sha256:" + "a" * 64}, {"protocol": PROTOCOL},
])
def test_directory_does_not_accept_native_selectors_other_scopes_or_digest_protocol(change):
    source, client = inventory(), directory_client()
    values = {**directory_request(source).model_dump(mode="json"), **change}
    with pytest.raises((ValueError, ValidationError)):
        verify_directory_read(values, source, client)
    assert client.calls == []


@pytest.mark.parametrize("change", [
    {"ClientId": "foreign-client"}, {"UserPoolId": "foreign-pool"},
    {"EnableTokenRevocation": "true"}, {"AccessTokenValidity": True},
    {"AccessTokenValidity": float("nan")},
    {"RefreshTokenRotation": {"Feature": "ENABLED", "RetryGracePeriodSeconds": 61}},
    {"AllowedOAuthScopes": ["scope"] * 51}, {"CallbackURLs": ["x" * 1025]},
    {"AccessTokenValidity": 0}, {"IdTokenValidity": 86401},
    {"RefreshTokenValidity": 315360001},
])
def test_directory_invalid_known_native_fields_are_not_coerced_into_a_safe_configuration(change):
    client = directory_client()
    client.views["controlledclient1"]["UserPoolClient"].update(change)
    with pytest.raises((ValueError, ValidationError)):
        directory_proof(client=client)


def test_directory_delegate_uses_fixed_qualified_invocation_and_returns_only_safe_configuration():
    original = directory_proof()
    client = Lambda(canonical_bytes(original.model_dump(mode="json", exclude_none=True)))
    result = delegate(client).directory(SCOPE, original.pin_ref, pin_digest=original.pin_digest)
    assert result == original.configuration.model_dump(mode="json", exclude_none=True)
    selected = DirectoryReadRequest.model_validate_json(client.calls[0]["Payload"])
    assert selected.protocol == DIRECTORY_PROTOCOL
    assert set(selected.model_dump()) == {
        "protocol", "scope_ref", "pin_ref", "pin_digest", "inventory_digest"}


@pytest.mark.parametrize("change", [
    {"scope_ref": SECOND_SCOPE}, {"pin_ref": "native:foreign"},
    {"pin_digest": "sha256:" + "a" * 64}, {"inventory_digest": "sha256:" + "a" * 64},
    {"protocol": PROTOCOL},
    {"observed_at": (NOW + timedelta(seconds=1)).isoformat()},
    {"expires_at": NOW.isoformat()},
    {"expires_at": (NOW + timedelta(seconds=61)).isoformat()},
    {"ClientSecret": "must-never-cross-api"},
])
def test_directory_delegate_rejects_unbound_or_stale_echo_and_unknown_configuration(change):
    original = directory_proof()
    values = original.model_dump(mode="json", exclude_none=True)
    if "ClientSecret" in change:
        values["configuration"].update(change)
    else:
        values.update(change)
    client = Lambda(canonical_bytes(values))
    with pytest.raises(ValueError) as error:
        delegate(client).directory(SCOPE, original.pin_ref, pin_digest=original.pin_digest)
    assert str(error.value) == "Native identity directory verification unavailable"


@pytest.mark.parametrize("mode", ["wrong-version", "function-error", "oversized", "missing-echo"])
def test_directory_delegate_fails_closed_on_unavailable_or_unqualified_reply(mode):
    original = directory_proof()
    client = Lambda(canonical_bytes(original.model_dump(mode="json", exclude_none=True)))
    if mode == "wrong-version":
        client.version = "8"
    elif mode == "function-error":
        client.error = "Unhandled"
    elif mode == "oversized":
        client.response = b" " * (module.MAX_DIRECTORY_REPLY_BYTES + 1)
    else:
        values = original.model_dump(mode="json", exclude_none=True)
        values.pop("pin_digest")
        client.response = canonical_bytes(values)
    with pytest.raises(ValueError, match="Native identity directory verification unavailable"):
        delegate(client).directory(SCOPE, original.pin_ref, pin_digest=original.pin_digest)


def test_handler_dispatches_two_closed_protocols_and_directory_errors_reveal_no_provider_details(monkeypatch):
    source, client = inventory(), directory_client()
    monkeypatch.setattr(module, "load_native_read_inventory", lambda: (source, REGION))
    monkeypatch.setattr(module, "_client", lambda service, region: client)
    event = directory_request(source).model_dump(mode="json")
    result = module.lambda_handler(event, None)
    assert DirectoryReadProof.model_validate(result).configuration.ClientId == "controlledclient1"
    assert "secret" not in canonical_bytes(result).decode().lower()
    digest_result = module.lambda_handler(request(source, client).model_dump(mode="json"), None)
    assert NativeReadProof.model_validate(digest_result).digest == request(source, client).expected_digest

    def native_failure(**_arguments):
        raise ValueError("provider error contains a raw native secret")

    client.describe_user_pool_client = native_failure
    assert module.lambda_handler(event, None) == {
        "protocol": DIRECTORY_PROTOCOL, "error_code": "native_read_unavailable"}


def test_directory_event_cannot_supply_inventory_location_before_any_loader_or_identity_io(monkeypatch):
    calls = []
    monkeypatch.setattr(module, "load_native_read_inventory", lambda: calls.append("inventory"))
    event = {**directory_request().model_dump(mode="json"), "bucket": "browser-selected"}
    assert module.lambda_handler(event, None) == {
        "protocol": DIRECTORY_PROTOCOL, "error_code": "native_read_unavailable"}
    assert calls == []


def test_directory_and_inventory_share_stable_physical_client_codec_without_version_or_secret():
    issuer = f"https://cognito-idp.{REGION}.amazonaws.com/us-west-2_controlled"
    selected = directory_client_pin(issuer, "controlledclient1", ACCOUNT)
    assert selected.ref == "identity-client:" + content_digest({
        "issuer": issuer, "client_id": "controlledclient1"})[7:]
    assert selected.resource_arn == POOL
    assert selected.kind == "cognito-client" and selected.purpose == "workload-identity"
    assert selected.client_id == "controlledclient1"
    assert directory_client_pin(issuer, "controlledclient2", ACCOUNT).ref != selected.ref
    source = NativeReadInventory.create((
        {"scope_ref": "application:reference", "pin": selected},
    ))
    result = verify_directory_read(
        directory_request(source, scope="application:reference").model_dump(mode="json"),
        source, directory_client(), clock=lambda: NOW)
    assert result.configuration.ClientId == selected.client_id


@pytest.mark.parametrize("issuer,client_id,account", [
    ("https://caller.invalid/us-west-2_controlled", "controlledclient1", ACCOUNT),
    ("https://cognito-idp.us-west-2.amazonaws.com/us-west-2_controlled/", "controlledclient1", ACCOUNT),
    ("https://cognito-idp.us-west-2.amazonaws.com/eu-west-1_controlled", "controlledclient1", ACCOUNT),
    ("https://cognito-idp.us-west-2.amazonaws.com/us-west-2_controlled", "bad\nclient", ACCOUNT),
    ("https://cognito-idp.us-west-2.amazonaws.com/us-west-2_controlled", "controlledclient1", "*"),
])
def test_directory_codec_rejects_non_owned_issuer_invalid_client_and_non_exact_account(
    issuer, client_id, account,
):
    with pytest.raises((ValueError, ValidationError)):
        directory_client_pin(issuer, client_id, account)
