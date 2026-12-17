"""Native pinned platform configuration and current Cognito authority adapter.

Only deployment configuration chooses this composition. No browser chooses an
S3 object, role, provider factory, signer or actor lookup.
"""

from __future__ import annotations

import hashlib
import hmac
import os
import re
from dataclasses import dataclass
from functools import lru_cache

from fastapi import HTTPException
from pydantic import Field, model_serializer, model_validator

from agentic_harness.shared.identity import (
    AuthenticationError,
    IdentityProviderKind,
    PrincipalType,
    StaticSecurityDomainMapper,
)
from agentic_harness.shared.identity.authentication.cognito import cognito_pool
from aigp_console_api.auth import ConsolePrincipal, _claim_values, _json_mapping, _policy_authorizer
from aigp_console_api.onboarding.canonical import parse_finite_json
from aigp_console_api.onboarding.platform import (
    PlatformConfiguration,
    PlatformRegistrationComposition,
)
from aigp_console_api.operations_contracts import AssetOwnership, ResourceInstance
from aigp_console_api.providers.aws.approved_adapters import ApprovedApplicationAdapter
from aigp_console_api.providers.aws.consumer_projection import (
    DEFAULT_OBSERVATION_RETENTION_SECONDS,
    MAXIMUM_OBSERVATION_RETENTION_SECONDS,
    MINIMUM_OBSERVATION_RETENTION_SECONDS,
    ConsumerProjectionBinding,
)
from aigp_console_api.providers.aws.coordination_runtime_continuation import (
    ApprovedCoordinationRuntimeContinuation,
)
from aigp_console_api.providers.aws.runtime_observations import (
    LambdaRuntimeBinding,
    LambdaRuntimeObserver,
)
from aigp_console_api.providers.aws.shared_gateway_configuration import SharedGatewayConfiguration

PREFIX = "AIGP_CONSOLE_ONBOARDING_CONFIGURATION_"
MAX_BYTES = 512 * 1024


class AwsPlatformConfiguration(PlatformConfiguration):
    shared_gateway: SharedGatewayConfiguration | None = None
    # Storage history is deployment-owned and separate from the monetary
    # composition and each observation's short current-proof freshness window.
    consumer_observation_retention_seconds: int = Field(
        default=DEFAULT_OBSERVATION_RETENTION_SECONDS, strict=True,
        ge=MINIMUM_OBSERVATION_RETENTION_SECONDS, le=MAXIMUM_OBSERVATION_RETENTION_SECONDS,
    )
    application_adapters: tuple[ApprovedApplicationAdapter, ...] = Field(default=(), max_length=128)
    # The owned mapping is outside each adapter to keep its target digest finite.
    # It preserves the historical maintenance receipt while native/current
    # authority and read/CAS checks continue against the actual current adapter.
    coordination_runtime_continuations: tuple[ApprovedCoordinationRuntimeContinuation, ...] = Field(
        default=(), max_length=128)
    consumer_projection_bindings: tuple[ConsumerProjectionBinding, ...] = Field(default=(), max_length=128)
    lambda_runtime_bindings: tuple[LambdaRuntimeBinding, ...] = Field(default=(), max_length=128)
    # Independently approved inventory snapshots are presentation evidence,
    # never allocation policy, runtime health, or identity grants.
    resource_inventory: tuple[ResourceInstance, ...] = Field(default=(), max_length=128)
    application_ownership: dict[str, AssetOwnership] = Field(default_factory=dict, max_length=128)

    @model_serializer(mode="wrap")
    def historical_runtime_configuration(self, serializer):
        values = serializer(self)
        if not self.coordination_runtime_continuations:
            values.pop("coordination_runtime_continuations", None)
        return values

    @model_validator(mode="after")
    def exact_runtime_continuations(self):
        keys = tuple((value.scope_ref, value.adapter_ref, value.policy_ref)
                     for value in self.coordination_runtime_continuations)
        if len(keys) != len(set(keys)):
            raise ValueError("Owned runtime continuations require unique scope/adapter/policy selections")
        for value in self.coordination_runtime_continuations:
            matches = tuple(adapter for adapter in self.application_adapters
                            if (adapter.scope_ref, adapter.adapter_ref)
                            == (value.scope_ref, value.adapter_ref))
            if len(matches) != 1:
                raise ValueError("Owned runtime continuation has no exact current approved adapter")
            value.maintenance_configuration_digest(matches[0], value.policy_ref)
        return self

    @model_validator(mode="after")
    def exact_application_adapters_and_feeds(self):
        scopes = {(p.allocation_policy.application_ref, p.allocation_policy.environment,
                   p.allocation_policy.scope_ref) for p in self.profiles}
        for entries in (self.application_adapters, self.consumer_projection_bindings):
            if any((e.application_ref, e.environment, e.scope_ref) not in scopes for e in entries):
                raise ValueError("Native application adapters/feeds require exact approved scopes")
        if len({e.scope_ref for e in self.application_adapters}) != len(self.application_adapters):
            raise ValueError("Native application adapter scopes must be unique")
        keys = {(e.table_arn, e.partition_key_name, e.partition_value) for e in self.consumer_projection_bindings}
        if len(keys) != len(self.consumer_projection_bindings):
            raise ValueError("Native feed partitions cannot overlap application authority")
        if any(sum(e.scope_ref == scope for e in self.consumer_projection_bindings) > 8
               for _app, _environment, scope in scopes):
            raise ValueError("Native feeds are limited to eight exact partitions per scope")
        if self.shared_gateway is not None:
            for client in self.shared_gateway.clients:
                identity = (client.application_ref, client.environment, client.scope_ref)
                owned_resources = {
                    ref for entry in self.application_adapters
                    if (entry.application_ref, entry.environment, entry.scope_ref) == identity
                    for ref in (entry.target_binding_ref, *entry.allowed_target_identities)
                } | {
                    ref for entry in self.lambda_runtime_bindings
                    if (entry.application_ref, entry.environment, entry.scope_ref) == identity
                    for ref in (entry.binding_ref, entry.qualified_function_arn)
                }
                producer = client.projection
                matches = [
                    reader for reader in self.consumer_projection_bindings
                    if reader.model_dump(exclude={"resource_refs"}) == producer.model_dump(exclude={"resource_refs"})
                ]
                # A deployment-approved observer can cover the accounting producer
                # plus an explicitly bound client runtime. It cannot broaden the
                # producer's partition, sources, evidence classes or query bounds.
                if identity not in scopes or len(matches) != 1:
                    raise ValueError("Gateway clients must bind approved registration scopes and projection feeds")
                resources = set(matches[0].resource_refs)
                if (not set(producer.resource_refs) <= resources
                        or resources - set(producer.resource_refs) - owned_resources
                        or any(re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9._:@/+%-]{0,511}", ref) is None
                               for ref in resources)):
                    raise ValueError("Gateway observer resources require exact same-scope runtime authority")
        return self

    @model_validator(mode="after")
    def unique_inventory(self):
        if len({row.resource_ref for row in self.resource_inventory}) != len(self.resource_inventory):
            raise ValueError("Approved inventory must have unique resource references")
        if any(row.instance_kind != "registered-resource" or row.ownership is None
               or row.inventory is None
               or row.status_source != "aws:reviewed-platform-inventory"
               or row.status != "registered" or row.observed_at is not None or row.expires_at is not None
               or row.cost is not None for row in self.resource_inventory):
            raise ValueError("Platform inventory snapshots cannot manufacture runtime or billing observations")
        return self

    @model_validator(mode="after")
    def exact_native_observation_bindings(self):
        scopes = {(profile.allocation_policy.application_ref, profile.allocation_policy.environment,
                   profile.allocation_policy.scope_ref) for profile in self.profiles}
        if (len({binding.binding_ref for binding in self.lambda_runtime_bindings})
                != len(self.lambda_runtime_bindings)
                or any((binding.application_ref, binding.environment, binding.scope_ref) not in scopes
                       for binding in self.lambda_runtime_bindings)):
            raise ValueError("Native runtime observations require exact unique approved application scopes")
        if any(sum(binding.scope_ref == scope for binding in self.lambda_runtime_bindings) > 8
               for _app, _environment, scope in scopes):
            raise ValueError("Native runtime observation queries are limited to eight bindings per scope")
        return self


def validate_configuration(value):
    """Closed producer/consumer schema without reflecting private actor locators."""
    if not isinstance(value, dict) or value.get("schema_version") != "aigp.platform-registration.v1":
        raise invalid("artifact_schema")
    try:
        return AwsPlatformConfiguration.model_validate(value)
    except Exception:
        raise invalid("artifact_schema") from None


def invalid(reason):
    # Fail closed without reflecting approved metadata, usernames or native errors.
    return RuntimeError(f"Approved platform onboarding configuration is invalid ({reason}).")


@dataclass(frozen=True)
class ConfigurationReference:
    bucket: str
    key: str
    version: str
    digest: str
    region: str | None


# DR24 A1: the pin's AppConfig profile in the Gateway control application (PREFIX + APPLICATION, ENVIRONMENT, PROFILE).
PIN_FIELDS = ("APPLICATION", "ENVIRONMENT", "PROFILE")


@lru_cache(maxsize=4)
def _pin_reader(application, environment, profile, region):
    import boto3

    from agentic_harness.shared.aws import sdk_config
    from aigp_console_api.providers.aws.override_reader import (
        AppConfigDocumentReader,
        ApprovedConfigurationPin,
    )
    client = boto3.client("appconfigdata", region_name=region, config=sdk_config(connect_timeout=3, read_timeout=5))
    return AppConfigDocumentReader(client, ApprovedConfigurationPin,
                                   application=application, environment=environment, profile=profile)


def pinned_values(environ):
    """The pin from its one owner, the AppConfig profile ``host.py approved-configuration`` deploys, polled and cached
    like the Gateway head; a pin older than the staleness bound, or invalid, refuses (fail closed)."""
    ids = [environ.get(PREFIX + name) for name in PIN_FIELDS]
    if not all(ids):
        raise invalid("incomplete_pin")
    try:
        pin = _pin_reader(*ids, environ.get("AWS_REGION")).current()
    except Exception:
        raise invalid("pin_unavailable") from None
    return [pin.bucket, pin.key, pin.version, pin.sha256]


def head_reference(pin, environ=None):
    """DR24 A5: the reference a Gateway head's copied pin names, under the same checks as the pin profile's."""
    environ = os.environ if environ is None else environ
    bucket = environ.get("AIGP_CONSOLE_MANIFEST_BUCKET")
    return configured_reference({PREFIX + "BUCKET": bucket, PREFIX + "KEY": pin.key, PREFIX + "VERSION": pin.version,
                                 PREFIX + "SHA256": pin.sha256, "AIGP_CONSOLE_MANIFEST_BUCKET": bucket,
                                 "AWS_REGION": environ.get("AWS_REGION")})


def configured_reference(environ=None):
    environ = os.environ if environ is None else environ
    values = [environ.get(PREFIX + name) for name in ("BUCKET", "KEY", "VERSION", "SHA256")]
    compact = environ.get(PREFIX.rstrip("_"))
    if environ.get(PREFIX + "PROFILE"):
        if compact is not None or any(value is not None for value in values):
            raise invalid("ambiguous_reference")
        values = pinned_values(environ)
    elif compact is not None:
        if not isinstance(compact, str) or any(value is not None for value in values):
            raise invalid("ambiguous_reference")
        values = compact.split("\n")
        if len(values) != 4:
            raise invalid("incomplete_reference")
    if not all(isinstance(value, str) and value for value in values):
        raise invalid("incomplete_reference")
    bucket, key, version, digest = values
    if bucket != environ.get("AIGP_CONSOLE_MANIFEST_BUCKET"):
        raise invalid("bucket_mismatch")
    if re.fullmatch(r"[0-9a-f]{64}", digest) is None \
            or key != f"approved-platform/onboarding/{digest}.json":
        raise invalid("content_reference")
    if version == "null" or len(version) > 1024 or any(ord(char) <= 32 or ord(char) == 127 for char in version):
        raise invalid("version_reference")
    return ConfigurationReference(bucket, key, version, digest, environ.get("AWS_REGION"))


def _read(reference, client):
    try:
        response = client.get_object(Bucket=reference.bucket, Key=reference.key, VersionId=reference.version)
        stream = response["Body"]
    except Exception:
        raise invalid("artifact_unavailable") from None
    try:
        size = response.get("ContentLength")
        if (response.get("VersionId") != reference.version or type(size) is not int
                or not 0 < size <= MAX_BYTES):
            raise invalid("artifact_metadata")
        content = stream.read(MAX_BYTES + 1)
        if not isinstance(content, bytes) or len(content) != size or len(content) > MAX_BYTES:
            raise invalid("artifact_size")
        if not hmac.compare_digest(hashlib.sha256(content).hexdigest(), reference.digest):
            raise invalid("digest_mismatch")
        return validate_configuration(parse_finite_json(content, maximum_bytes=MAX_BYTES))
    except RuntimeError:
        raise
    except Exception:
        raise invalid("artifact_schema") from None
    finally:
        try:
            stream.close()
        except Exception:
            pass


@lru_cache(maxsize=4)
def _load(reference):
    import boto3

    from agentic_harness.shared.aws import sdk_config
    return _read(reference, boto3.client("s3", region_name=reference.region,
                                        config=sdk_config(connect_timeout=3, read_timeout=5)))


def load_configuration(*, environ=None, client=None, reference=None):
    reference = configured_reference(environ) if reference is None else reference
    configuration = _read(reference, client) if client is not None else _load(reference)
    # Return detached objects so no caller changes the cached authority.
    return AwsPlatformConfiguration.model_validate(configuration.model_dump(mode="json"))


class CognitoCurrentPrincipal:
    def __init__(self, configuration, *, client=None, environ=None):
        self.configuration, self.client = configuration, client
        self.environ = os.environ if environ is None else environ

    def __call__(self, identity):
        issuer = self.environ.get("AIGP_CONSOLE_JWT_ISSUER", "")
        try:
            pool = cognito_pool(issuer)
        except ValueError:
            pool = None
        audience = _claim_values(self.environ.get("AIGP_CONSOLE_JWT_AUDIENCE", ""))
        tenant = self.environ.get("AIGP_CONSOLE_ISSUER_TENANT_ID")
        username = self.configuration.actor_usernames.get(identity.subject_key)
        if (pool is None or not tenant or not username
                or identity.identity_provider != IdentityProviderKind.COGNITO
                or identity.principal_type != PrincipalType.HUMAN
                or identity.issuer_id != issuer or identity.provider_tenant_id != tenant
                or identity.client_id not in audience):
            raise HTTPException(403, "Current scoped native identity authority is unavailable.")
        client = self.client
        if client is None:
            import boto3

            from agentic_harness.shared.aws import sdk_config
            client = boto3.client("cognito-idp", region_name=pool.region,
                                  config=sdk_config(connect_timeout=3, read_timeout=5, max_attempts=1))
        user = client.admin_get_user(UserPoolId=pool.pool_id, Username=username)
        attributes = {item["Name"]: item["Value"] for item in user.get("UserAttributes", [])}
        subject = attributes.get("sub")
        if (user.get("Username") != username or not user.get("Enabled")
                or user.get("UserStatus") not in {"CONFIRMED", "EXTERNAL_PROVIDER"}
                or not isinstance(subject, str)
                or hashlib.sha256("|".join((issuer, tenant, subject)).encode()).hexdigest()
                   != identity.subject_key):
            raise HTTPException(403, "Current native identity is disabled, changed or unavailable.")
        groups, token = [], None
        for _ in range(4):
            args = {"UserPoolId": pool.pool_id, "Username": username, "Limit": 60}
            if token:
                args["NextToken"] = token
            response = client.admin_list_groups_for_user(**args)
            groups.extend(row["GroupName"] for row in response.get("Groups", []))
            token = response.get("NextToken")
            if not token:
                break
        if token or len(groups) != len(set(groups)):
            raise HTTPException(403, "Current identity groups exceed the approved lookup bounds.")
        role_actions = _json_mapping("AIGP_CONSOLE_ROLE_ACTIONS")
        group_scopes = _json_mapping("AIGP_CONSOLE_GROUP_SCOPES")
        tenant_mapping = _json_mapping("AIGP_CONSOLE_PROVIDER_TENANT_MAPPINGS")
        try:
            current_identity = StaticSecurityDomainMapper(tenant_mapping, require_mapping=True).map_principal(identity)
        except AuthenticationError:
            raise HTTPException(403, "Current identity security-domain authority is unavailable.") from None
        if current_identity.security_domain_id != identity.security_domain_id:
            raise HTTPException(403, "Current identity security-domain authority changed.")
        if not group_scopes:
            raise invalid("explicit_scope_grants_required")
        roles = tuple(sorted(groups))
        actions = frozenset(action for role in roles for action in role_actions.get(role, ()))
        scopes = frozenset(scope for role in roles for scope in group_scopes.get(role, ()))
        return ConsolePrincipal(
            identity=identity.model_copy(update={"roles": roles}), actions=actions, scope_refs=scopes,
            action_scope_refs={
                action: frozenset(scope for role in roles if action in role_actions.get(role, ())
                                  for scope in group_scopes.get(role, ())) for action in actions
            },
            policy_authorizer=_policy_authorizer(),
        )


def configure(service):
    configuration = load_configuration()
    approved = tuple(profile.allocation_policy for profile in configuration.profiles)
    existing = {(value.application_ref, value.environment): value for value in service.policies}
    existing_refs = {value.policy_ref: value for value in service.policies}
    for policy in approved:
        old = existing.get((policy.application_ref, policy.environment))
        by_ref = existing_refs.get(policy.policy_ref)
        if (old is not None and old != policy) or (by_ref is not None and by_ref != policy):
            raise invalid("allocation_policy_conflict")
    # The exact private configuration is the platform's allocation authority,
    # never a manifest submitted by the application or browser.
    service.policies = tuple({policy.policy_ref: policy for policy in (*service.policies, *approved)}.values())
    PlatformRegistrationComposition(service, configuration, principal_resolver=CognitoCurrentPrincipal(configuration))
    if configuration.application_adapters:
        from aigp_console_api.providers.aws.application_onboarding import (
            ApprovedApplicationComposition,
        )
        ApprovedApplicationComposition(service, configuration)
    if configuration.consumer_projection_bindings:
        from aigp_console_api.providers.aws.consumer_projection import ConsumerProjectionReader
        service.consumer_projection_reader = ConsumerProjectionReader(
            configuration.consumer_projection_bindings,
            retention_seconds=configuration.consumer_observation_retention_seconds,
        )
        from aigp_console_api.providers.aws.consumer_observations import (
            ConsumerObservationsProvider,
        )
        service.consumer_observation_provider = ConsumerObservationsProvider(service.consumer_projection_reader)
        from aigp_console_api.providers.aws.consumer_telemetry import ConsumerTelemetryProvider
        service.consumer_telemetry_provider = ConsumerTelemetryProvider(service.consumer_projection_reader)
    if configuration.lambda_runtime_bindings:
        service.runtime_observation_provider = LambdaRuntimeObserver(configuration.lambda_runtime_bindings)
