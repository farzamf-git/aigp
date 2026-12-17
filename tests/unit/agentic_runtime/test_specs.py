from __future__ import annotations

import inspect

import boto3
import pytest
from botocore.validate import ParamValidator
from pydantic import ValidationError

from agentic_harness.execution.runtime.agentcore import (
    EnvironmentConfiguration,
    FilesystemConfiguration,
    FilesystemKind,
    JwtAuthorizerConfiguration,
    JwtClaimOperator,
    JwtClaimValidation,
    JwtClaimValueType,
    LifecycleConfiguration,
    MemoryBinding,
    MemoryMode,
    NetworkConfiguration,
    NetworkMode,
    OtelConfiguration,
    RequestHeaderConfiguration,
    RuntimePlatformVersion,
    RuntimeProtocol,
    RuntimeSpec,
    VpcConfiguration,
    compose_runtime_environment,
)
from agentic_harness.execution.runtime.agentcore.errors import RuntimeConfigurationError


@pytest.mark.parametrize("platform", list(RuntimePlatformVersion))
@pytest.mark.parametrize(("idle", "lifetime"), [(60, 60), (900, 28_800), (28_800, 28_800)])
def test_microvm_lifecycle_boundary_is_independent_of_platform(platform, idle, lifetime):
    spec = RuntimeSpec(
        platform_version=platform,
        lifecycle=LifecycleConfiguration(
            idle_session_timeout_seconds=idle, max_lifetime_seconds=lifetime
        ),
    )
    for operation in ("create", "update"):
        assert spec.to_agentcore_configuration(operation=operation)["lifecycleConfiguration"] == {
            "idleRuntimeSessionTimeout": idle,
            "maxLifetime": lifetime,
        }
    if platform is RuntimePlatformVersion.V1:
        assert spec.to_starter_toolkit_configuration()["max_lifetime"] == lifetime


@pytest.mark.parametrize("platform", list(RuntimePlatformVersion))
@pytest.mark.parametrize(("idle", "lifetime"), [(60, 28_801), (28_801, 28_801)])
def test_microvm_rejects_instances_lifetime_before_serialization(platform, idle, lifetime):
    lifecycle = LifecycleConfiguration(
        idle_session_timeout_seconds=idle, max_lifetime_seconds=lifetime
    )
    with pytest.raises(ValidationError, match="microVM"):
        RuntimeSpec(platform_version=platform, lifecycle=lifecycle)
    # Pydantic's unvalidated copy seam must not bypass the provider serializers.
    bypassed = RuntimeSpec().model_copy(
        update={"platform_version": platform, "lifecycle": lifecycle}
    )
    for operation in ("create", "update"):
        with pytest.raises(RuntimeConfigurationError, match="microVM"):
            bypassed.to_agentcore_configuration(operation=operation)
    with pytest.raises(RuntimeConfigurationError, match="microVM"):
        bypassed.to_starter_toolkit_configuration()


@pytest.mark.parametrize("platform", list(RuntimePlatformVersion))
def test_instances_accept_fourteen_days_and_generic_lifecycle_retains_bounds(platform):
    spec = RuntimeSpec(
        platform_version=platform,
        capacity_provider_arn="arn:aws:bedrock-agentcore:us-east-1:123456789012:capacity-provider/cp",
        lifecycle=LifecycleConfiguration(
            idle_session_timeout_seconds=1_209_600, max_lifetime_seconds=1_209_600
        ),
    )
    for operation in ("create", "update"):
        assert spec.to_agentcore_configuration(operation=operation)["lifecycleConfiguration"] == {
            "idleRuntimeSessionTimeout": 1_209_600,
            "maxLifetime": 1_209_600,
        }
    for values in (
        {"max_lifetime_seconds": 1_209_601},
        {"idle_session_timeout_seconds": 59},
        {"idle_session_timeout_seconds": 61, "max_lifetime_seconds": 60},
    ):
        with pytest.raises(ValidationError):
            LifecycleConfiguration(**values)


def test_runtime_serializer_revalidates_nested_unvalidated_lifecycle_copy():
    lifecycle = LifecycleConfiguration().model_copy(update={"max_lifetime_seconds": 1_209_601})
    bypassed = RuntimeSpec().model_copy(update={"lifecycle": lifecycle})
    with pytest.raises(ValidationError):
        bypassed.to_agentcore_configuration()


def _spec() -> RuntimeSpec:
    return RuntimeSpec(
        protocol=RuntimeProtocol.MCP,
        network=NetworkConfiguration(
            mode=NetworkMode.VPC,
            vpc=VpcConfiguration(
                subnet_ids=("subnet-0123456789abcdef0",),
                security_group_ids=("sg-0123456789abcdef0",),
                require_service_s3_endpoint=True,
            ),
        ),
        jwt_authorizer=JwtAuthorizerConfiguration(
            discovery_url="https://issuer.example.com/.well-known/openid-configuration",
            allowed_audiences=("runtime-api",),
            allowed_scopes=("runtime.invoke",),
            custom_claims=(
                JwtClaimValidation(
                    claim_name="tenant",
                    value_type=JwtClaimValueType.STRING,
                    operator=JwtClaimOperator.EQUALS,
                    match_value="trusted",
                ),
            ),
        ),
        request_headers=RequestHeaderConfiguration(
            allowlist=("traceparent", "tracestate", "baggage", "x-job-ref")
        ),
        lifecycle=LifecycleConfiguration(
            idle_session_timeout_seconds=900,
            max_lifetime_seconds=28_800,
        ),
        filesystems=(
            FilesystemConfiguration(
                kind=FilesystemKind.SESSION_STORAGE,
                mount_path="/tmp/session",
            ),
        ),
        environment=EnvironmentConfiguration(variables={"APP_MODE": "production"}),
        otel=OtelConfiguration(service_name="example-agent"),
        memory=MemoryBinding(
            mode=MemoryMode.STM_AND_LTM,
            memory_ref="memory:example",
            actor_id_source="identity.principal_ref",
            session_id_source="runtime.session_id",
        ),
    )


def test_agentcore_configuration_matches_installed_sdk_shape() -> None:
    parameters = {
        "agentRuntimeName": "example",
        "agentRuntimeArtifact": {
            "containerConfiguration": {
                "containerUri": "123456789012.dkr.ecr.us-east-1.amazonaws.com/example:sha"
            }
        },
        "roleArn": "arn:aws:iam::123456789012:role/example",
        **_spec().to_agentcore_configuration(),
    }
    service = boto3.Session(region_name="us-east-1")._session.get_service_model(
        "bedrock-agentcore-control"
    )
    shape = service.operation_model("CreateAgentRuntime").input_shape
    report = ParamValidator().validate(parameters, shape)
    assert report.has_errors() is False, report.generate_report()

    config = _spec().to_agentcore_configuration()
    assert config["protocolConfiguration"] == {"serverProtocol": "MCP"}
    assert "metadataConfiguration" not in config
    assert config["environmentVariables"]["OTEL_PROPAGATORS"] == "tracecontext,baggage,xray"
    assert "memoryBinding" not in config

    update_parameters = {
        "agentRuntimeId": "example-runtime-id",
        "agentRuntimeArtifact": parameters["agentRuntimeArtifact"],
        "roleArn": parameters["roleArn"],
        **_spec().to_agentcore_configuration(operation="update"),
    }
    update_shape = service.operation_model("UpdateAgentRuntime").input_shape
    update_report = ParamValidator().validate(update_parameters, update_shape)
    assert update_report.has_errors() is False, update_report.generate_report()
    assert update_parameters["metadataConfiguration"] == {"requireMMDSV2": True}


def test_runtime_instances_omit_network_for_create_and_update_sdk_shapes() -> None:
    spec = _spec().model_copy(
        update={
            "platform_version": RuntimePlatformVersion.V1,
            "capacity_provider_arn": (
                "arn:aws:bedrock-agentcore:us-east-1:123456789012:capacity-provider/example"
            ),
        }
    )
    service = boto3.Session(region_name="us-east-1")._session.get_service_model(
        "bedrock-agentcore-control"
    )
    common = {
        "agentRuntimeArtifact": {
            "containerConfiguration": {
                "containerUri": "123456789012.dkr.ecr.us-east-1.amazonaws.com/example:sha"
            }
        },
        "roleArn": "arn:aws:iam::123456789012:role/example",
    }
    create = {
        "agentRuntimeName": "example",
        **common,
        **spec.to_agentcore_configuration(operation="create"),
    }
    update = {
        "agentRuntimeId": "example-runtime-id",
        **common,
        **spec.to_agentcore_configuration(operation="update"),
    }
    for operation, parameters in (
        ("CreateAgentRuntime", create),
        ("UpdateAgentRuntime", update),
    ):
        assert "networkConfiguration" not in parameters
        assert parameters["capacityProviderConfiguration"] == {
            "capacityProviderArn": spec.capacity_provider_arn
        }
        report = ParamValidator().validate(
            parameters,
            service.operation_model(operation).input_shape,
        )
        assert report.has_errors() is False, report.generate_report()


def test_starter_toolkit_mapping_keeps_memory_as_mode_and_ref_outside_sdk() -> None:
    config = _spec().to_starter_toolkit_configuration()
    assert config["protocol"] == "MCP"
    assert config["memory_mode"] == "STM_AND_LTM"
    assert config["vpc_enabled"] is True
    assert config["disable_otel"] is False

    toolkit = pytest.importorskip("bedrock_agentcore_starter_toolkit")
    configure_parameters = inspect.signature(toolkit.Runtime.configure).parameters
    assert set(config).issubset(configure_parameters)


def test_runtime_environment_enables_agentcore_unified_traces() -> None:
    environment = _spec().runtime_environment_variables()
    assert environment["AGENT_OBSERVABILITY_ENABLED"] == "true"
    assert environment["UNIFIED_TRACES_DESTINATION_ENABLED"] == "true"
    assert environment["OTEL_SERVICE_NAME"] == "example-agent"
    assert environment["OTEL_PROPAGATORS"] == "tracecontext,baggage,xray"


def test_runtime_environment_composer_rejects_conflicts_and_api_overflow() -> None:
    with pytest.raises(RuntimeError, match="conflicting values"):
        compose_runtime_environment({"MODE": "one"}, {"MODE": "two"})

    with pytest.raises(ValidationError):
        compose_runtime_environment({f"VALUE_{index}": "set" for index in range(51)})


def test_runtime_environment_composer_can_omit_configuration_owned_flags() -> None:
    environment = compose_runtime_environment(
        {"FEATURE_ENABLED": "true", "RESOURCE_ARN": "arn:example"},
        omit_keys={"FEATURE_ENABLED"},
    )

    assert environment == {"RESOURCE_ARN": "arn:example"}


def test_disabled_otel_emits_no_runtime_observability_environment() -> None:
    spec = _spec().model_copy(update={"otel": OtelConfiguration(enabled=False)})
    environment = spec.runtime_environment_variables()
    assert "AGENT_OBSERVABILITY_ENABLED" not in environment
    assert "UNIFIED_TRACES_DESTINATION_ENABLED" not in environment


def test_spec_rejects_public_vpc_secret_environment_and_credential_headers() -> None:
    with pytest.raises(ValidationError):
        NetworkConfiguration(
            mode=NetworkMode.PUBLIC,
            vpc=VpcConfiguration(
                subnet_ids=("subnet-0123456789abcdef0",),
                security_group_ids=("sg-0123456789abcdef0",),
            ),
        )
    with pytest.raises(ValidationError, match="secret-like"):
        EnvironmentConfiguration(variables={"API_KEY": "do-not-store"})
    with pytest.raises(ValidationError, match="credential-bearing"):
        RequestHeaderConfiguration(allowlist=("authorization",))


def test_environment_allows_opaque_secret_references_but_not_secret_values() -> None:
    environment = EnvironmentConfiguration(
        variables={
            "CACHE_HMAC_SECRET_ID": "arn:aws:secretsmanager:us-east-1:1:secret:cache",
            "EXPORTER_SECRET_REF": "secretsmanager://observability/exporter",
        }
    )

    assert environment.variables["CACHE_HMAC_SECRET_ID"].startswith("arn:aws:")
    with pytest.raises(ValidationError, match="secret-like"):
        EnvironmentConfiguration(variables={"CACHE_HMAC_SECRET": "plaintext"})


def test_filesystem_union_and_lifecycle_fail_closed() -> None:
    with pytest.raises(ValidationError, match="requires access_point_arn"):
        FilesystemConfiguration(
            kind=FilesystemKind.EFS_ACCESS_POINT,
            mount_path="/mnt/data",
        )
    with pytest.raises(ValidationError, match="must not exceed"):
        LifecycleConfiguration(
            idle_session_timeout_seconds=3_600,
            max_lifetime_seconds=900,
        )
