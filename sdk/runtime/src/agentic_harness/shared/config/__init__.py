"""Shared configuration foundation for agentic platforms.

``agentic_harness.shared.config`` sits just above ``agentic_harness.shared.contracts`` and gives the platform
packages and applications a common way to define and load configuration:

- **models/base** — :class:`ConfigModel` (strict, mutable,
  validate-on-assignment base for config sections).
- **aws** — :class:`AwsEnvironment` plus region/client and ambient-credential
  helpers. Runtime credential values are excluded from serialization.
- **features** — compatibility exports for historical feature bases plus the
  canonical cross-cutting HITL settings contract.
- **loading/loader** — :func:`load_yaml` (optional fallback or required
  fail-closed mode) and
  :func:`build_section` (map a YAML section onto a config model).
- **credentials** — :func:`resolve_aws_environment` (probe the ambient AWS
  credential surface into an :class:`AwsEnvironment`).
- **env** — :func:`apply_env_overrides` (declarative in-place env overrides) and
  :func:`env_bool` (the shared truthy-string parser).
- **secrets** — :func:`resolve_secret` (Secrets Manager with env fallback).
- **paths** — :class:`ProjectPaths` and :func:`resolve_under` (project-root path
  resolution).
- **references** — strict generated infrastructure-reference manifests with
  source ownership, provenance/digest validation, and environment overlay.
- **cache** — :func:`cached_loader` (memoized singleton settings accessor).

Depends only on ``agentic_harness.shared.contracts`` and the standard library; boto3 is imported
lazily, so importing this package never touches AWS, and it never imports
application code.
"""

from importlib import import_module

from agentic_harness.shared.config.base import (
    AwsEnvironment,
    ConfigModel,
    as_region,
    client_kwargs,
)
from agentic_harness.shared.config.cache import cached_loader
from agentic_harness.shared.config.compiled import (
    CompiledBindingSubject,
    CompiledBundleExpectation,
    ValidatedCompiledConfiguration,
    load_compiled_configuration,
    load_compiled_configuration_directory,
)
from agentic_harness.shared.config.credentials import resolve_aws_environment
from agentic_harness.shared.config.env import apply_env_overrides, env_bool
from agentic_harness.shared.config.loader import build_section, load_yaml
from agentic_harness.shared.config.paths import ProjectPaths, resolve_under
from agentic_harness.shared.config.references import (
    INFRASTRUCTURE_REFERENCES_FILENAME,
    RUNTIME_REFERENCE_BUNDLE_ENV,
    RUNTIME_REFERENCE_BUNDLE_MAX_CHARS,
    InfrastructureReferenceManifest,
    InfrastructureReferenceMetadata,
    apply_infrastructure_reference_file,
    apply_reference_overlay,
    apply_runtime_reference_bundle,
    decode_runtime_reference_bundle,
    encode_runtime_reference_bundle,
    infrastructure_references_path,
    load_infrastructure_references,
    load_reference_overlay,
    persist_infrastructure_references,
)
from agentic_harness.shared.config.secrets import resolve_secret

_IDENTITY_CONFIG_EXPORTS = frozenset(
    {
        "BaseAuthConfig",
        "BaseCognitoAuthConfig",
        "BaseOidcAuthConfig",
        "BaseWorkloadAuthConfig",
    }
)
_FEATURE_EXPORTS = frozenset(
    {
        "BaseAgentCorePolicyGuardrailConfig",
        "BaseAuditObservabilityConfig",
        "BaseAwsObservabilityConfig",
        "BaseCachingConfig",
        "BaseCdConfig",
        "BaseDeploymentSecurityConfig",
        "BaseEvaluationConfig",
        "BaseFinOpsConfig",
        "BaseGatewayConfig",
        "BaseHealthConfig",
        "BaseHitlConfig",
        "BaseJourneyObservabilityConfig",
        "BaseLogObservabilityConfig",
        "BaseMemoryConfig",
        "BaseMetricObservabilityConfig",
        "BaseModelGuardrailConfig",
        "BaseObservabilityConfig",
        "BasePromptGovernanceConfig",
        "BaseRoutingConfig",
        "BaseRoutingTargetConfig",
        "BaseStorageConfig",
        "BaseTemporalConfig",
        "BaseTracingObservabilityConfig",
        "PlatformFeatureSettings",
    }
)


def __getattr__(name: str):
    """Load feature models lazily so owner packages remain import-order safe."""

    if name in _IDENTITY_CONFIG_EXPORTS:
        module_name = "agentic_harness.shared.identity.config"
    elif name in _FEATURE_EXPORTS:
        module_name = "agentic_harness.shared.config.features"
    else:
        raise AttributeError(name)
    value = getattr(import_module(module_name), name)
    globals()[name] = value
    return value

__all__ = [
    "ConfigModel",
    "AwsEnvironment",
    "as_region",
    "client_kwargs",
    "load_yaml",
    "build_section",
    "resolve_aws_environment",
    "apply_env_overrides",
    "env_bool",
    "BaseModelGuardrailConfig",
    "BaseAgentCorePolicyGuardrailConfig",
    "BaseOidcAuthConfig",
    "BaseCognitoAuthConfig",
    "BaseWorkloadAuthConfig",
    "BaseAuthConfig",
    "BaseCachingConfig",
    "BaseCdConfig",
    "BaseStorageConfig",
    "BasePromptGovernanceConfig",
    "BaseTemporalConfig",
    "BaseJourneyObservabilityConfig",
    "BaseTracingObservabilityConfig",
    "BaseLogObservabilityConfig",
    "BaseMetricObservabilityConfig",
    "BaseAuditObservabilityConfig",
    "BaseAwsObservabilityConfig",
    "BaseObservabilityConfig",
    "BaseMemoryConfig",
    "BaseEvaluationConfig",
    "BaseFinOpsConfig",
    "BaseGatewayConfig",
    "BaseHealthConfig",
    "BaseHitlConfig",
    "BaseRoutingTargetConfig",
    "BaseRoutingConfig",
    "BaseDeploymentSecurityConfig",
    "PlatformFeatureSettings",
    "resolve_secret",
    "ProjectPaths",
    "resolve_under",
    "INFRASTRUCTURE_REFERENCES_FILENAME",
    "RUNTIME_REFERENCE_BUNDLE_ENV",
    "RUNTIME_REFERENCE_BUNDLE_MAX_CHARS",
    "InfrastructureReferenceMetadata",
    "InfrastructureReferenceManifest",
    "infrastructure_references_path",
    "load_infrastructure_references",
    "load_reference_overlay",
    "apply_infrastructure_reference_file",
    "apply_reference_overlay",
    "encode_runtime_reference_bundle",
    "decode_runtime_reference_bundle",
    "apply_runtime_reference_bundle",
    "persist_infrastructure_references",
    "cached_loader",
    "CompiledBindingSubject",
    "CompiledBundleExpectation",
    "ValidatedCompiledConfiguration",
    "load_compiled_configuration",
    "load_compiled_configuration_directory",
]
