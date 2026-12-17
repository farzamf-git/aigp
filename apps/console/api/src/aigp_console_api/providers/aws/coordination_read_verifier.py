"""Fixed-version secret-bearing reads, with digest-only replies to the API.

The inventory is a separately pinned deployment artifact. It contains physical
read selectors, never its own Lambda ARN, expected environment fingerprints or
the Console configuration digest, so publishing a version has no self-hash cycle.
"""

from __future__ import annotations

import hashlib
import hmac
import os
import re
from datetime import UTC, datetime, timedelta
from typing import Annotated, Literal

from pydantic import AwareDatetime, Field, StrictBool, model_validator

from agentic_harness.shared.contracts import ImmutableSchema
from agentic_harness.shared.identity.authentication.cognito import cognito_pool
from aigp_console_api.onboarding.canonical import parse_finite_json
from aigp_console_api.onboarding.workflow_windows import ORDINARY_WORKFLOW_WINDOW_SECONDS
from aigp_console_api.onboarding_contracts import canonical_bytes, content_digest
from aigp_console_api.providers.aws.coordination_owner import (
    Digest,
    NativeCoordinationReadPin,
    Ref,
    native_read_projection,
)

PROTOCOL = "aigp.native-read-verifier.v1"
DIRECTORY_PROTOCOL = "aigp.identity-client-directory.v1"
INVENTORY_SCHEMA = "aigp.native-read-inventory.v1"
MAX_INVENTORY_BYTES = 128 * 1024
MAX_REPLY_BYTES = 4096
MAX_DIRECTORY_REPLY_BYTES = 256 * 1024


class NativeReadInventoryEntry(ImmutableSchema):
    scope_ref: Ref
    pin: NativeCoordinationReadPin

    @model_validator(mode="after")
    def credential_read_only(self):
        if self.pin.kind != "cognito-client" or self.pin.purpose != "workload-identity":
            raise ValueError("This verifier accepts only approved Cognito workload identity reads")
        return self


class NativeReadInventory(ImmutableSchema):
    schema_version: Literal["aigp.native-read-inventory.v1"] = INVENTORY_SCHEMA
    entries: tuple[NativeReadInventoryEntry, ...] = Field(min_length=1, max_length=64)
    inventory_digest: Digest

    def content(self):
        return self.model_dump(mode="json", exclude={"inventory_digest"})

    @model_validator(mode="after")
    def closed_inventory(self):
        keys = tuple((entry.scope_ref, entry.pin.ref) for entry in self.entries)
        if len(keys) != len(set(keys)):
            raise ValueError("Native read inventory requires unique scoped selectors")
        if self.inventory_digest != content_digest(self.content()):
            raise ValueError("Native read inventory differs from its immutable digest")
        return self

    @classmethod
    def create(cls, entries):
        values = {
            "schema_version": INVENTORY_SCHEMA,
            "entries": tuple(
                NativeReadInventoryEntry.model_validate(
                    entry.model_dump(mode="json") if isinstance(entry, NativeReadInventoryEntry) else entry
                ).model_dump(mode="json") for entry in entries
            ),
        }
        return cls(**values, inventory_digest=content_digest(values))


class NativeReadVerifierBinding(ImmutableSchema):
    function_arn: str = Field(
        pattern=r"^arn:aws(?:-[a-z0-9-]+)?:lambda:[a-z0-9-]+:[0-9]{12}:function:[A-Za-z0-9_-]{1,64}:[1-9][0-9]{0,18}$"
    )
    inventory_digest: Digest


class NativeReadRequest(ImmutableSchema):
    protocol: Literal["aigp.native-read-verifier.v1"]
    scope_ref: Ref
    pin_ref: Ref
    pin_digest: Digest
    inventory_digest: Digest
    expected_digest: Digest


class DirectoryReadRequest(ImmutableSchema):
    protocol: Literal["aigp.identity-client-directory.v1"]
    scope_ref: Ref
    pin_ref: Ref
    pin_digest: Digest
    inventory_digest: Digest


DirectoryString = Annotated[str, Field(min_length=1, max_length=1024)]
DirectoryStrings = Annotated[tuple[DirectoryString, ...], Field(max_length=100)]
DirectoryScopes = Annotated[
    tuple[Annotated[str, Field(min_length=1, max_length=256)], ...], Field(max_length=50)
]
SafeAccessValidity = Annotated[int, Field(strict=True, ge=1, le=86400)]


class SafeRefreshTokenRotation(ImmutableSchema):
    Feature: Literal["ENABLED", "DISABLED"]
    RetryGracePeriodSeconds: Annotated[int, Field(strict=True, ge=0, le=60)] | None = None


class SafeCognitoClientConfiguration(ImmutableSchema):
    """An explicit public directory projection, never the native response."""

    ClientId: str = Field(min_length=1, max_length=128)
    UserPoolId: str = Field(min_length=1, max_length=55)
    ClientName: str | None = Field(default=None, min_length=1, max_length=128)
    CallbackURLs: DirectoryStrings | None = None
    LogoutURLs: DirectoryStrings | None = None
    AllowedOAuthFlows: Annotated[
        tuple[Literal["code", "implicit", "client_credentials"], ...], Field(max_length=3)
    ] | None = None
    AllowedOAuthScopes: DirectoryScopes | None = None
    SupportedIdentityProviders: DirectoryStrings | None = None
    AllowedOAuthFlowsUserPoolClient: StrictBool | None = None
    PreventUserExistenceErrors: Literal["LEGACY", "ENABLED"] | None = None
    EnableTokenRevocation: StrictBool | None = None
    RefreshTokenRotation: SafeRefreshTokenRotation | None = None
    AccessTokenValidity: SafeAccessValidity | None = None
    IdTokenValidity: SafeAccessValidity | None = None
    RefreshTokenValidity: Annotated[int, Field(strict=True, ge=0, le=315360000)] | None = None


class NativeReadProof(ImmutableSchema):
    protocol: Literal["aigp.native-read-verifier.v1"]
    scope_ref: Ref
    pin_ref: Ref
    pin_digest: Digest
    inventory_digest: Digest
    observed_at: AwareDatetime
    expires_at: AwareDatetime
    digest: Digest

    @model_validator(mode="after")
    def bounded_freshness(self):
        if not 0 < (self.expires_at - self.observed_at).total_seconds() <= ORDINARY_WORKFLOW_WINDOW_SECONDS:
            raise ValueError("Native read verifier proof is fresh for at most twenty minutes")
        return self


class DirectoryReadProof(ImmutableSchema):
    protocol: Literal["aigp.identity-client-directory.v1"]
    scope_ref: Ref
    pin_ref: Ref
    pin_digest: Digest
    inventory_digest: Digest
    observed_at: AwareDatetime
    expires_at: AwareDatetime
    configuration: SafeCognitoClientConfiguration

    @model_validator(mode="after")
    def bounded_freshness(self):
        if not 0 < (self.expires_at - self.observed_at).total_seconds() <= 60:
            raise ValueError("Directory verification is fresh for at most sixty seconds")
        return self


class NativeReadUnavailable(ImmutableSchema):
    protocol: Literal["aigp.native-read-verifier.v1"] = PROTOCOL
    error_code: Literal["native_read_unavailable"] = "native_read_unavailable"


class DirectoryReadUnavailable(ImmutableSchema):
    protocol: Literal["aigp.identity-client-directory.v1"] = DIRECTORY_PROTOCOL
    error_code: Literal["native_read_unavailable"] = "native_read_unavailable"


def _now(clock):
    value = clock()
    if not isinstance(value, datetime) or value.tzinfo is None or value.utcoffset() is None:
        raise ValueError("Native verification requires a trusted aware clock")
    return value.astimezone(UTC)


def directory_client_pin(issuer, client_id, account_id):
    """Stable approved-client selector shared by directory and inventory assembly."""
    try:
        pool = cognito_pool(issuer, account_id=account_id or "")
    except ValueError as error:
        raise ValueError("Directory identity requires an exact account and Cognito issuer") from error
    return NativeCoordinationReadPin(
        ref="identity-client:" + content_digest({"issuer": issuer, "client_id": client_id})[7:],
        kind="cognito-client", purpose="workload-identity",
        resource_arn=pool.arn,
        client_id=client_id,
    )


def _inventory_pin(request, inventory):
    inventory = NativeReadInventory.model_validate(
        inventory.model_dump(mode="json") if isinstance(inventory, NativeReadInventory) else inventory)
    if request.inventory_digest != inventory.inventory_digest:
        raise ValueError("Native read inventory changed")
    entries = tuple(entry for entry in inventory.entries
                    if (entry.scope_ref, entry.pin.ref) == (request.scope_ref, request.pin_ref))
    if len(entries) != 1:
        raise ValueError("Native read selector is outside approved scoped inventory")
    pin = entries[0].pin
    if content_digest(pin) != request.pin_digest:
        raise ValueError("Native physical read selector differs from approved policy")
    return pin


def _client_configuration(pin, client):
    pool_id = pin.resource_arn.split(":", 5)[5].removeprefix("userpool/")
    result = client.describe_user_pool_client(UserPoolId=pool_id, ClientId=pin.client_id)
    row = result.get("UserPoolClient", {})
    if row.get("UserPoolId") != pool_id or row.get("ClientId") != pin.client_id:
        raise ValueError("Native workload identity differs from its approved physical selector")
    return result


def verify_native_read(event, inventory, client, *, clock=None):
    """Read one inventory-selected client. Neither raw metadata nor secret escapes."""
    request = NativeReadRequest.model_validate(event)
    pin = _inventory_pin(request, inventory)
    result = _client_configuration(pin, client)
    digest = content_digest(native_read_projection(pin, result))
    if not hmac.compare_digest(digest, request.expected_digest):
        raise ValueError("Native workload identity fingerprint changed")
    observed = _now(clock or (lambda: datetime.now(UTC)))
    return NativeReadProof(
        protocol=PROTOCOL, scope_ref=request.scope_ref, pin_ref=request.pin_ref,
        pin_digest=request.pin_digest,
        inventory_digest=inventory.inventory_digest, digest=digest,
        observed_at=observed,
        expires_at=observed + timedelta(seconds=ORDINARY_WORKFLOW_WINDOW_SECONDS),
    )


def verify_directory_read(event, inventory, client, *, clock=None):
    """Return only the existing directory's safe fields for an approved client."""
    request = DirectoryReadRequest.model_validate(event)
    pin = _inventory_pin(request, inventory)
    row = _client_configuration(pin, client)["UserPoolClient"]
    values = {name: row[name] for name in SafeCognitoClientConfiguration.model_fields if name in row}
    if isinstance(values.get("RefreshTokenRotation"), dict):
        values["RefreshTokenRotation"] = {
            name: values["RefreshTokenRotation"][name]
            for name in SafeRefreshTokenRotation.model_fields
            if name in values["RefreshTokenRotation"]
        }
    configuration = SafeCognitoClientConfiguration.model_validate(values)
    observed = _now(clock or (lambda: datetime.now(UTC)))
    return DirectoryReadProof(
        protocol=DIRECTORY_PROTOCOL, scope_ref=request.scope_ref, pin_ref=request.pin_ref,
        pin_digest=request.pin_digest, inventory_digest=request.inventory_digest,
        configuration=configuration, observed_at=observed,
        expires_at=observed + timedelta(seconds=60),
    )


class LambdaNativeReadDelegate:
    """API-facing delegate; its role needs only this exact qualified invocation."""

    def __init__(self, binding, client, *, clock=None):
        self.binding = NativeReadVerifierBinding.model_validate(
            binding.model_dump(mode="json") if isinstance(binding, NativeReadVerifierBinding) else binding)
        self.client = client
        self.clock = clock or (lambda: datetime.now(UTC))

    def verify(self, scope_ref, pin_ref, expected_digest, *, pin_digest):
        request = NativeReadRequest(
            protocol=PROTOCOL, scope_ref=scope_ref, pin_ref=pin_ref,
            pin_digest=pin_digest,
            inventory_digest=self.binding.inventory_digest, expected_digest=expected_digest,
        )
        try:
            response = self.client.invoke(
                FunctionName=self.binding.function_arn, InvocationType="RequestResponse",
                Payload=canonical_bytes(request),
            )
            if (response.get("StatusCode") != 200 or response.get("FunctionError") is not None
                    or response.get("ExecutedVersion") != self.binding.function_arn.rsplit(":", 1)[1]):
                raise ValueError("Fixed native verifier invocation is unavailable")
            payload = response["Payload"]
            raw = payload.read(MAX_REPLY_BYTES + 1) if hasattr(payload, "read") else payload
            proof = NativeReadProof.model_validate(parse_finite_json(raw, maximum_bytes=MAX_REPLY_BYTES))
            if ((proof.scope_ref, proof.pin_ref, proof.pin_digest, proof.inventory_digest, proof.digest)
                    != (request.scope_ref, request.pin_ref, request.pin_digest,
                        request.inventory_digest, request.expected_digest)
                    or not proof.observed_at <= _now(self.clock) < proof.expires_at):
                raise ValueError("Fixed native verifier proof is not exact and current")
            return proof.digest
        except Exception:
            raise ValueError("Native workload identity verification unavailable") from None

    def directory(self, scope_ref, pin_ref, *, pin_digest):
        request = DirectoryReadRequest(
            protocol=DIRECTORY_PROTOCOL, scope_ref=scope_ref, pin_ref=pin_ref,
            pin_digest=pin_digest, inventory_digest=self.binding.inventory_digest,
        )
        try:
            response = self.client.invoke(
                FunctionName=self.binding.function_arn, InvocationType="RequestResponse",
                Payload=canonical_bytes(request),
            )
            if (response.get("StatusCode") != 200 or response.get("FunctionError") is not None
                    or response.get("ExecutedVersion") != self.binding.function_arn.rsplit(":", 1)[1]):
                raise ValueError("Fixed directory verifier invocation is unavailable")
            payload = response["Payload"]
            raw = payload.read(MAX_DIRECTORY_REPLY_BYTES + 1) if hasattr(payload, "read") else payload
            proof = DirectoryReadProof.model_validate(
                parse_finite_json(raw, maximum_bytes=MAX_DIRECTORY_REPLY_BYTES))
            if ((proof.scope_ref, proof.pin_ref, proof.pin_digest, proof.inventory_digest)
                    != (request.scope_ref, request.pin_ref, request.pin_digest, request.inventory_digest)
                    or not proof.observed_at <= _now(self.clock) < proof.expires_at):
                raise ValueError("Fixed directory verifier proof is not exact and current")
            return proof.configuration.model_dump(mode="json", exclude_none=True)
        except Exception:
            raise ValueError("Native identity directory verification unavailable") from None


def _client(service, region):
    import boto3

    from agentic_harness.shared.aws import sdk_config
    return boto3.client(service, region_name=region,
        config=sdk_config(connect_timeout=2, read_timeout=3, total_max_attempts=1))


def load_native_read_inventory(*, environ=None, s3_client=None):
    """Load only a reviewed S3 version and raw SHA; an event supplies no location."""
    env = os.environ if environ is None else environ
    prefix = "AIGP_NATIVE_READ_"
    account, region = env.get(prefix + "ACCOUNT_ID", ""), env.get(prefix + "REGION", "")
    bucket = env.get(prefix + "INVENTORY_BUCKET", "")
    key, version = env.get(prefix + "INVENTORY_KEY", ""), env.get(prefix + "INVENTORY_VERSION", "")
    digest = env.get(prefix + "INVENTORY_SHA256", "")
    if (re.fullmatch(r"[0-9]{12}", account) is None
            or re.fullmatch(r"[a-z0-9-]{3,32}", region) is None
            or re.fullmatch(r"[a-z0-9][a-z0-9.-]{1,61}[a-z0-9]", bucket) is None
            or not key.startswith("approved-platform/") or len(key) > 1024
            or any(part in {"", ".", ".."} for part in key.split("/"))
            or any(ord(c) < 32 or ord(c) == 127 for c in key + version)
            or not 1 <= len(version) <= 1024 or version == "null"
            or re.fullmatch(r"[0-9a-f]{64}", digest) is None):
        raise ValueError("Immutable native read inventory binding is unavailable")
    client = s3_client or _client("s3", region)
    response = client.get_object(
        Bucket=bucket, Key=key, VersionId=version, ExpectedBucketOwner=account)
    body = response["Body"]
    raw = body.read(MAX_INVENTORY_BYTES + 1) if hasattr(body, "read") else body
    if (response.get("VersionId") != version or not isinstance(raw, bytes)
            or len(raw) > MAX_INVENTORY_BYTES
            or not hmac.compare_digest(hashlib.sha256(raw).hexdigest(), digest)):
        raise ValueError("Native read inventory bytes changed")
    inventory = NativeReadInventory.model_validate(parse_finite_json(raw, maximum_bytes=MAX_INVENTORY_BYTES))
    if any(entry.pin.resource_arn.split(":")[3:5] != [region, account]
           for entry in inventory.entries):
        raise ValueError("Native read inventory escapes its approved account/Region")
    return inventory, region


def lambda_handler(event, context):
    """A dedicated Lambda entrypoint. Failures expose only a constant code."""
    directory = isinstance(event, dict) and event.get("protocol") == DIRECTORY_PROTOCOL
    try:
        model = DirectoryReadRequest if directory else NativeReadRequest
        request = model.model_validate(event)
        inventory, region = load_native_read_inventory()
        verify = verify_directory_read if directory else verify_native_read
        proof = verify(request.model_dump(mode="json"), inventory, _client("cognito-idp", region))
        return proof.model_dump(mode="json", exclude_none=True)
    except Exception:
        failure = DirectoryReadUnavailable if directory else NativeReadUnavailable
        return failure().model_dump(mode="json")
