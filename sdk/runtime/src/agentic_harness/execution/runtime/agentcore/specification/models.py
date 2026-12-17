"""Pure immutable AgentCore Runtime configuration specifications."""

from __future__ import annotations

import re
from collections.abc import Collection, Mapping
from enum import StrEnum
from typing import Any, Literal
from urllib.parse import urlparse

from pydantic import Field, field_validator, model_validator

from agentic_harness.execution.runtime.agentcore.errors import RuntimeConfigurationError
from agentic_harness.shared.contracts import ImmutableSchema
from agentic_harness.shared.contracts.execution import RuntimeProtocol

_ENV_KEY = re.compile(r"^[A-Za-z_][A-Za-z0-9_]{0,255}$")
_SECRET_KEY_PARTS = (
    "access_key",
    "api_key",
    "authorization",
    "client_secret",
    "credential",
    "password",
    "private_key",
    "refresh_token",
    "secret",
    "session_token",
)
_SAFE_SECRET_REFERENCE_SUFFIXES = ("_SECRET_ID", "_SECRET_ARN", "_SECRET_REF")


class NetworkMode(StrEnum):
    """AgentCore Runtime network mode."""

    PUBLIC = "PUBLIC"
    VPC = "VPC"


class RuntimePlatformVersion(StrEnum):
    """AgentCore Runtime platform lifecycle selected for provisioning."""

    V1 = "V1"
    V2 = "V2"


class VpcConfiguration(ImmutableSchema):
    """Subnets and security groups used by VPC mode."""

    subnet_ids: tuple[str, ...] = Field(min_length=1)
    security_group_ids: tuple[str, ...] = Field(min_length=1)
    require_service_s3_endpoint: bool = False

    @field_validator("subnet_ids")
    @classmethod
    def _subnet_format(cls, values: tuple[str, ...]) -> tuple[str, ...]:
        if any(not value.startswith("subnet-") for value in values):
            raise ValueError("subnet IDs must start with 'subnet-'")
        return values

    @field_validator("security_group_ids")
    @classmethod
    def _security_group_format(cls, values: tuple[str, ...]) -> tuple[str, ...]:
        if any(not value.startswith("sg-") for value in values):
            raise ValueError("security group IDs must start with 'sg-'")
        return values


class NetworkConfiguration(ImmutableSchema):
    """Public or VPC runtime networking."""

    mode: NetworkMode = NetworkMode.PUBLIC
    vpc: VpcConfiguration | None = None

    @model_validator(mode="after")
    def _mode_matches_vpc(self) -> NetworkConfiguration:
        if self.mode is NetworkMode.VPC and self.vpc is None:
            raise ValueError("VPC mode requires vpc configuration")
        if self.mode is NetworkMode.PUBLIC and self.vpc is not None:
            raise ValueError("public mode must not include vpc configuration")
        return self

    def to_aws(self) -> dict[str, Any]:
        result: dict[str, Any] = {"networkMode": self.mode.value}
        if self.vpc is not None:
            result["networkModeConfig"] = {
                "securityGroups": list(self.vpc.security_group_ids),
                "subnets": list(self.vpc.subnet_ids),
                "requireServiceS3Endpoint": self.vpc.require_service_s3_endpoint,
            }
        return result


class JwtClaimValueType(StrEnum):
    """Shape of a custom inbound JWT claim."""

    STRING = "STRING"
    STRING_ARRAY = "STRING_ARRAY"


class JwtClaimOperator(StrEnum):
    """AgentCore custom-claim comparison operator."""

    EQUALS = "EQUALS"
    CONTAINS = "CONTAINS"
    CONTAINS_ANY = "CONTAINS_ANY"


class JwtClaimValidation(ImmutableSchema):
    """One custom JWT claim requirement."""

    claim_name: str = Field(min_length=1, max_length=128)
    value_type: JwtClaimValueType
    operator: JwtClaimOperator
    match_value: str | tuple[str, ...]

    @model_validator(mode="after")
    def _value_matches_type(self) -> JwtClaimValidation:
        if self.value_type is JwtClaimValueType.STRING and not isinstance(self.match_value, str):
            raise ValueError("STRING claims require a string match_value")
        if self.value_type is JwtClaimValueType.STRING_ARRAY and isinstance(self.match_value, str):
            raise ValueError("STRING_ARRAY claims require a tuple match_value")
        return self

    def to_aws(self) -> dict[str, Any]:
        value: dict[str, Any]
        if isinstance(self.match_value, str):
            value = {"matchValueString": self.match_value}
        else:
            value = {"matchValueStringList": list(self.match_value)}
        return {
            "inboundTokenClaimName": self.claim_name,
            "inboundTokenClaimValueType": self.value_type.value,
            "authorizingClaimMatchValue": {
                "claimMatchValue": value,
                "claimMatchOperator": self.operator.value,
            },
        }


class AllowedWorkloadConfiguration(ImmutableSchema):
    """Identity-owned workload references accepted by a JWT authorizer."""

    hosting_environment_arns: tuple[str, ...] = ()
    workload_identity_names: tuple[str, ...] = ()

    @model_validator(mode="after")
    def _nonempty(self) -> AllowedWorkloadConfiguration:
        if not self.hosting_environment_arns and not self.workload_identity_names:
            raise ValueError("allowed workload configuration must not be empty")
        return self

    def to_aws(self) -> dict[str, Any]:
        result: dict[str, Any] = {}
        if self.hosting_environment_arns:
            result["hostingEnvironments"] = [{"arn": arn} for arn in self.hosting_environment_arns]
        if self.workload_identity_names:
            result["workloadIdentities"] = list(self.workload_identity_names)
        return result


class JwtAuthorizerConfiguration(ImmutableSchema):
    """Reference-only custom JWT authorizer configuration."""

    discovery_url: str
    allowed_audiences: tuple[str, ...] = ()
    allowed_clients: tuple[str, ...] = ()
    allowed_scopes: tuple[str, ...] = ()
    advertised_scope_mapping: dict[str, str] = Field(default_factory=dict)
    custom_claims: tuple[JwtClaimValidation, ...] = ()
    allowed_workloads: AllowedWorkloadConfiguration | None = None

    @field_validator("discovery_url")
    @classmethod
    def _https_discovery(cls, value: str) -> str:
        parsed = urlparse(value)
        if parsed.scheme.lower() != "https" or not parsed.netloc:
            raise ValueError("JWT discovery_url must be an absolute HTTPS URL")
        return value

    def to_aws(self) -> dict[str, Any]:
        jwt: dict[str, Any] = {"discoveryUrl": self.discovery_url}
        optional = {
            "allowedAudience": list(self.allowed_audiences),
            "allowedClients": list(self.allowed_clients),
            "allowedScopes": list(self.allowed_scopes),
            "advertisedScopeMapping": dict(self.advertised_scope_mapping),
            "customClaims": [claim.to_aws() for claim in self.custom_claims],
        }
        jwt.update({key: value for key, value in optional.items() if value})
        if self.allowed_workloads is not None:
            jwt["allowedWorkloadConfiguration"] = self.allowed_workloads.to_aws()
        return {"customJWTAuthorizer": jwt}


class RequestHeaderConfiguration(ImmutableSchema):
    """Headers AgentCore may forward into the runtime container."""

    allowlist: tuple[str, ...] = Field(min_length=1, max_length=20)

    @field_validator("allowlist")
    @classmethod
    def _normalize(cls, values: tuple[str, ...]) -> tuple[str, ...]:
        normalized = tuple(
            dict.fromkeys(value.strip().lower() for value in values if value.strip())
        )
        if not normalized:
            raise ValueError("request header allowlist must not be empty")
        forbidden = {"authorization", "cookie", "proxy-authorization", "set-cookie"}
        if forbidden.intersection(normalized):
            raise ValueError("credential-bearing headers must not be forwarded")
        return normalized

    def to_aws(self) -> dict[str, Any]:
        return {"requestHeaderAllowlist": list(self.allowlist)}


class LifecycleConfiguration(ImmutableSchema):
    """AgentCore runtime session and instance lifetime bounds."""

    idle_session_timeout_seconds: int = Field(default=900, ge=60, le=1_209_600)
    max_lifetime_seconds: int = Field(default=28_800, ge=60, le=1_209_600)

    @model_validator(mode="after")
    def _idle_not_longer_than_lifetime(self) -> LifecycleConfiguration:
        if self.idle_session_timeout_seconds > self.max_lifetime_seconds:
            raise ValueError("idle session timeout must not exceed maximum lifetime")
        return self

    def to_aws(self) -> dict[str, int]:
        return {
            "idleRuntimeSessionTimeout": self.idle_session_timeout_seconds,
            "maxLifetime": self.max_lifetime_seconds,
        }


class FilesystemKind(StrEnum):
    """AgentCore filesystem mount variants."""

    SESSION_STORAGE = "session_storage"
    S3_FILES_ACCESS_POINT = "s3_files_access_point"
    EFS_ACCESS_POINT = "efs_access_point"
    CAPACITY_PROVIDER_VOLUME = "capacity_provider_volume"


class FilesystemConfiguration(ImmutableSchema):
    """One exact AgentCore filesystem configuration union member."""

    kind: FilesystemKind
    mount_path: str = Field(min_length=1, max_length=1024, pattern=r"^/")
    access_point_arn: str | None = Field(default=None, min_length=1, max_length=2048)
    volume_name: str | None = Field(default=None, min_length=1, max_length=256)

    @model_validator(mode="after")
    def _union_fields(self) -> FilesystemConfiguration:
        access_kinds = {
            FilesystemKind.S3_FILES_ACCESS_POINT,
            FilesystemKind.EFS_ACCESS_POINT,
        }
        if self.kind in access_kinds and self.access_point_arn is None:
            raise ValueError(f"{self.kind.value} requires access_point_arn")
        if self.kind not in access_kinds and self.access_point_arn is not None:
            raise ValueError(f"{self.kind.value} must not include access_point_arn")
        if self.kind is FilesystemKind.CAPACITY_PROVIDER_VOLUME and self.volume_name is None:
            raise ValueError("capacity_provider_volume requires volume_name")
        if (
            self.kind is not FilesystemKind.CAPACITY_PROVIDER_VOLUME
            and self.volume_name is not None
        ):
            raise ValueError(f"{self.kind.value} must not include volume_name")
        return self

    def to_aws(self) -> dict[str, Any]:
        if self.kind is FilesystemKind.SESSION_STORAGE:
            return {"sessionStorage": {"mountPath": self.mount_path}}
        if self.kind is FilesystemKind.S3_FILES_ACCESS_POINT:
            return {
                "s3FilesAccessPoint": {
                    "accessPointArn": self.access_point_arn,
                    "mountPath": self.mount_path,
                }
            }
        if self.kind is FilesystemKind.EFS_ACCESS_POINT:
            return {
                "efsAccessPoint": {
                    "accessPointArn": self.access_point_arn,
                    "mountPath": self.mount_path,
                }
            }
        return {
            "capacityProviderVolume": {
                "volumeName": self.volume_name,
                "mountPath": self.mount_path,
            }
        }


class EnvironmentConfiguration(ImmutableSchema):
    """Non-secret environment variables with AgentCore API bounds."""

    variables: dict[str, str] = Field(default_factory=dict, max_length=50)

    @field_validator("variables")
    @classmethod
    def _safe_environment(cls, values: dict[str, str]) -> dict[str, str]:
        for key, value in values.items():
            if not _ENV_KEY.fullmatch(key):
                raise ValueError(f"invalid environment variable name: {key!r}")
            normalized = key.lower()
            is_secret_reference = key.upper().endswith(_SAFE_SECRET_REFERENCE_SUFFIXES)
            if not is_secret_reference and any(
                fragment in normalized for fragment in _SECRET_KEY_PARTS
            ):
                raise ValueError(f"secret-like environment variable is forbidden: {key!r}")
            if not isinstance(value, str):
                raise ValueError("environment variable values must be strings")
        return values


def compose_runtime_environment(
    *layers: Mapping[str, str],
    omit_keys: Collection[str] = (),
) -> dict[str, str]:
    """Compose non-secret runtime wiring and enforce AgentCore's API bounds.

    Layers may repeat a key only when they agree on its value. Consumers can
    omit application-configuration-owned flags while retaining deployment
    references such as resource names, ARNs, and endpoints.
    """

    omitted = frozenset(omit_keys)
    merged: dict[str, str] = {}
    for layer in layers:
        for key, value in layer.items():
            if key in omitted:
                continue
            previous = merged.get(key)
            if previous is not None and previous != value:
                raise RuntimeConfigurationError(
                    f"runtime environment variable {key!r} has conflicting values"
                )
            merged[key] = value
    return dict(EnvironmentConfiguration(variables=merged).variables)


class OtelConfiguration(ImmutableSchema):
    """AgentCore OTEL settings; exporter installation remains host-owned."""

    enabled: bool = True
    unified_traces_destination: bool = True
    service_name: str | None = Field(default=None, min_length=1, max_length=255)
    propagators: tuple[str, ...] = ("tracecontext", "baggage", "xray")
    exporter_otlp_endpoint: str | None = Field(default=None, min_length=1, max_length=2048)
    exporter_headers_secret_ref: str | None = Field(default=None, min_length=1, max_length=2048)

    def environment_variables(self) -> dict[str, str]:
        if not self.enabled:
            return {}
        result: dict[str, str] = {"AGENT_OBSERVABILITY_ENABLED": "true"}
        if self.unified_traces_destination:
            result["UNIFIED_TRACES_DESTINATION_ENABLED"] = "true"
        if self.service_name is not None:
            result["OTEL_SERVICE_NAME"] = self.service_name
        if self.propagators:
            result["OTEL_PROPAGATORS"] = ",".join(self.propagators)
        if self.exporter_otlp_endpoint is not None:
            result["OTEL_EXPORTER_OTLP_ENDPOINT"] = self.exporter_otlp_endpoint
        return result


class MemoryMode(StrEnum):
    """AgentCore starter-toolkit memory integration mode."""

    NO_MEMORY = "NO_MEMORY"
    STM_ONLY = "STM_ONLY"
    STM_AND_LTM = "STM_AND_LTM"


class MemoryBinding(ImmutableSchema):
    """Opaque seam to a memory package or AgentCore Memory resource."""

    mode: MemoryMode = MemoryMode.NO_MEMORY
    memory_ref: str | None = Field(default=None, min_length=1, max_length=2048)
    actor_id_source: str | None = Field(default=None, min_length=1, max_length=256)
    session_id_source: str | None = Field(default=None, min_length=1, max_length=256)

    @model_validator(mode="after")
    def _disabled_has_no_binding(self) -> MemoryBinding:
        if self.mode is MemoryMode.NO_MEMORY and any(
            value is not None
            for value in (self.memory_ref, self.actor_id_source, self.session_id_source)
        ):
            raise ValueError("NO_MEMORY must not include memory binding references")
        return self


class RuntimeSpec(ImmutableSchema):
    """Portable runtime configuration consumed by deployment composition."""

    protocol: RuntimeProtocol = RuntimeProtocol.HTTP
    network: NetworkConfiguration = Field(default_factory=NetworkConfiguration)
    jwt_authorizer: JwtAuthorizerConfiguration | None = None
    request_headers: RequestHeaderConfiguration | None = None
    lifecycle: LifecycleConfiguration = Field(default_factory=LifecycleConfiguration)
    filesystems: tuple[FilesystemConfiguration, ...] = Field(default=(), max_length=5)
    environment: EnvironmentConfiguration = Field(default_factory=EnvironmentConfiguration)
    otel: OtelConfiguration = Field(default_factory=OtelConfiguration)
    memory: MemoryBinding = Field(default_factory=MemoryBinding)
    platform_version: RuntimePlatformVersion = RuntimePlatformVersion.V1
    require_mmds_v2: bool = True
    capacity_provider_arn: str | None = Field(default=None, min_length=1, max_length=2048)

    @model_validator(mode="after")
    def validate_compute_lifecycle(self) -> RuntimeSpec:
        """MicroVM lifetimes are bounded independently of platform version."""

        try:
            self._validate_lifecycle()
        except RuntimeConfigurationError as exc:
            raise ValueError(str(exc)) from exc
        return self

    def _validate_lifecycle(self) -> None:
        # Revalidate on serialization as model_copy(update=...) deliberately
        # bypasses Pydantic validation, including validation of nested models.
        lifecycle = LifecycleConfiguration.model_validate(self.lifecycle.model_dump())
        if self.capacity_provider_arn is None and (
            lifecycle.idle_session_timeout_seconds > 28_800
            or lifecycle.max_lifetime_seconds > 28_800
        ):
            raise RuntimeConfigurationError(
                "microVM Runtime lifecycle values must not exceed 28,800 seconds; "
                "Instances requires an explicit capacity provider"
            )

    def _merged_environment(self) -> dict[str, str]:
        merged = dict(self.environment.variables)
        for key, value in self.otel.environment_variables().items():
            if key in merged and merged[key] != value:
                raise RuntimeConfigurationError(
                    f"environment variable {key!r} conflicts with OTEL configuration"
                )
            merged[key] = value
        if len(merged) > 50:
            raise RuntimeConfigurationError("AgentCore allows at most 50 environment variables")
        return merged

    def runtime_environment_variables(self) -> dict[str, str]:
        """Return the validated environment inherited by an AgentCore runtime."""

        return self._merged_environment()

    def to_agentcore_configuration(
        self,
        *,
        operation: Literal["create", "update"] = "create",
    ) -> dict[str, Any]:
        """Serialize fields accepted by the selected AgentCore control operation."""

        self._validate_lifecycle()
        result: dict[str, Any] = {
            "protocolConfiguration": {"serverProtocol": self.protocol.value},
            "lifecycleConfiguration": self.lifecycle.to_aws(),
            "platformVersion": self.platform_version.value,
        }
        if self.capacity_provider_arn is None:
            result["networkConfiguration"] = self.network.to_aws()
        if operation == "update":
            result["metadataConfiguration"] = {"requireMMDSV2": self.require_mmds_v2}
        if self.jwt_authorizer is not None:
            result["authorizerConfiguration"] = self.jwt_authorizer.to_aws()
        if self.request_headers is not None:
            result["requestHeaderConfiguration"] = self.request_headers.to_aws()
        environment = self._merged_environment()
        if environment:
            result["environmentVariables"] = environment
        if self.filesystems:
            result["filesystemConfigurations"] = [mount.to_aws() for mount in self.filesystems]
        if self.capacity_provider_arn is not None:
            result["capacityProviderConfiguration"] = {
                "capacityProviderArn": self.capacity_provider_arn
            }
        return result

    def to_starter_toolkit_configuration(self) -> dict[str, Any]:
        """Serialize the subset accepted by starter-toolkit ``Runtime.configure``."""

        self._validate_lifecycle()
        if (
            self.platform_version is RuntimePlatformVersion.V2
            or self.capacity_provider_arn is not None
        ):
            raise RuntimeConfigurationError(
                "starter-toolkit configuration is limited to Runtime V1 microVM; "
                "use the native AgentCore control-plane adapter for V2/Instances"
            )
        result: dict[str, Any] = {
            "protocol": self.protocol.value,
            "disable_otel": not self.otel.enabled,
            "memory_mode": self.memory.mode.value,
            "idle_timeout": self.lifecycle.idle_session_timeout_seconds,
            "max_lifetime": self.lifecycle.max_lifetime_seconds,
            "vpc_enabled": self.network.mode is NetworkMode.VPC,
        }
        if self.network.vpc is not None:
            result["vpc_subnets"] = list(self.network.vpc.subnet_ids)
            result["vpc_security_groups"] = list(self.network.vpc.security_group_ids)
        if self.jwt_authorizer is not None:
            result["authorizer_configuration"] = self.jwt_authorizer.to_aws()
        if self.request_headers is not None:
            result["request_header_configuration"] = self.request_headers.to_aws()
        return result
