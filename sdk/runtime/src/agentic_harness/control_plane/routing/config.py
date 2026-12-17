"""Routing-owned target and resilience configuration contracts."""

from __future__ import annotations

from pydantic import Field, model_validator

from agentic_harness.shared.config.base import ConfigModel
from agentic_harness.shared.contracts import InferenceApi, InferenceEndpoint


class BaseRoutingTargetConfig(ConfigModel):
    """Portable governed model-target definition."""

    name: str
    enabled: bool = True
    provider: str = Field(default="gateway", pattern="^(gateway|bedrock)$")
    invocation_mode: str = Field(default="gateway", pattern="^(gateway|direct_test_only)$")
    endpoint: InferenceEndpoint | None = None
    api: InferenceApi = InferenceApi.CONVERSE
    model_id: str | None = None
    use_request_model: bool = False
    region: str | None = None
    gateway_target_ref: str | None = None
    registry_record: str | None = None
    contract_ref: str | None = None
    prompt_ref: str | None = None
    guardrail_ref: str | None = None
    cost_profile_ref: str | None = None
    credential_authentication: str = Field(
        default="gateway_iam_role",
        pattern=("^(gateway_iam_role|caller_iam_credentials|jwt_passthrough|oauth|api_key|none)$"),
    )
    credential_provider_ref: str | None = None
    credential_scopes: list[str] = Field(default_factory=list)
    credential_oauth_flow: str | None = Field(default=None, pattern="^(m2m|obo|user_federation)$")
    credential_audience: str | None = None
    credential_allowed_workload_arns: list[str] = Field(default_factory=list)
    credential_consent_required: bool = False
    workload_identity_ref: str | None = None
    cedar_policy_refs: list[str] = Field(default_factory=list)
    rate_limit_refs: list[str] = Field(default_factory=list)
    complexity_tiers: list[str] = Field(default_factory=list)
    timeout_seconds: float = Field(default=60.0, gt=0, le=600)

    @model_validator(mode="after")
    def validate_target(self) -> BaseRoutingTargetConfig:
        expected_endpoint = (
            InferenceEndpoint.AGENTCORE_GATEWAY
            if self.invocation_mode == "gateway"
            else InferenceEndpoint.BEDROCK_RUNTIME
        )
        if self.endpoint is None:
            object.__setattr__(self, "endpoint", expected_endpoint)
        if self.use_request_model == (self.model_id is not None):
            raise ValueError("set exactly one of use_request_model or model_id")
        if self.invocation_mode == "gateway":
            if self.endpoint is not InferenceEndpoint.AGENTCORE_GATEWAY:
                raise ValueError("gateway targets require endpoint='agentcore_gateway'")
            required = {
                "gateway_target_ref": self.gateway_target_ref,
                "registry_record": self.registry_record,
                "contract_ref": self.contract_ref,
            }
            missing = [name for name, value in required.items() if not value]
            if missing:
                raise ValueError("gateway routing targets require " + ", ".join(sorted(missing)))
        if self.invocation_mode == "direct_test_only" and self.provider != "bedrock":
            raise ValueError("direct_test_only targets require provider='bedrock'")
        if (
            self.invocation_mode == "direct_test_only"
            and self.endpoint is InferenceEndpoint.AGENTCORE_GATEWAY
        ):
            raise ValueError("direct_test_only targets cannot use AgentCore Gateway")
        provider_modes = {"oauth", "api_key"}
        if (self.credential_authentication in provider_modes) != (
            self.credential_provider_ref is not None
        ):
            raise ValueError(
                "oauth/api_key targets require credential_provider_ref; other modes forbid it"
            )
        if self.credential_authentication == "oauth" and not self.credential_scopes:
            raise ValueError("oauth targets require credential_scopes")
        if self.credential_authentication != "oauth" and self.credential_scopes:
            raise ValueError("credential_scopes are valid only for oauth targets")
        if self.credential_authentication == "oauth":
            if not self.credential_oauth_flow:
                raise ValueError("oauth targets require credential_oauth_flow")
            if not self.credential_audience:
                raise ValueError("oauth targets require credential_audience")
            if not self.credential_allowed_workload_arns:
                raise ValueError("oauth targets require credential_allowed_workload_arns")
        elif (
            self.credential_oauth_flow
            or self.credential_audience
            or self.credential_allowed_workload_arns
            or self.credential_consent_required
        ):
            raise ValueError("OAuth delegation settings are valid only for oauth targets")
        allowed_tiers = {"simple", "moderate", "complex"}
        if len(self.complexity_tiers) != len(set(self.complexity_tiers)):
            raise ValueError("complexity_tiers must be unique")
        if not set(self.complexity_tiers) <= allowed_tiers:
            raise ValueError("complexity_tiers must contain simple, moderate, or complex")
        return self


class BaseRoutingConfig(ConfigModel):
    """Portable route-plan and bounded resilience controls."""

    enabled: bool = False
    plan_id: str = "agentic-model-route"
    plan_version: str = "v1"
    targets: list[BaseRoutingTargetConfig] = Field(default_factory=list)
    max_attempts_per_target: int = Field(default=3, ge=1, le=10)
    retry_base_delay_seconds: float = Field(default=0.2, ge=0, le=60)
    retry_max_delay_seconds: float = Field(default=10.0, ge=0, le=300)
    circuit_failure_threshold: int = Field(default=5, ge=1, le=100)
    circuit_reset_seconds: float = Field(default=30.0, gt=0, le=3600)
    semantic_mode: str = Field(default="off", pattern="^(off|shadow|serve)$")
    semantic_exemplar_path: str | None = None
    semantic_index_name: str = "agentic-routing-exemplars"
    semantic_similarity_threshold: float = Field(default=0.75, ge=0, le=1)
    semantic_top_k: int = Field(default=1, ge=1, le=100)
    semantic_exemplar_ttl_seconds: int = Field(default=31_536_000, ge=1)
    complexity_mode: str = Field(default="off", pattern="^(off|shadow|serve)$")
    complexity_calculator_version: str = "v1"
    complexity_feature_policy_version: str = "v1"
    complexity_simple_max: float = Field(default=0.35, ge=0, le=1)
    complexity_moderate_max: float = Field(default=0.7, ge=0, le=1)
    complexity_confidence_threshold: float = Field(default=0.6, ge=0, le=1)
    complexity_content_weight: float = Field(default=0.7, ge=0, le=1)
    complexity_tier_targets: dict[str, list[str]] = Field(default_factory=dict)
    complexity_require_semantic_match: bool = True
    complexity_estimator_enabled: bool = False
    complexity_estimator_target: BaseRoutingTargetConfig | None = None

    @model_validator(mode="after")
    def validate_plan(self) -> BaseRoutingConfig:
        enabled_targets = [target for target in self.targets if target.enabled]
        if self.enabled and not enabled_targets:
            raise ValueError("enabled routing requires at least one enabled target")
        names = [target.name for target in enabled_targets]
        if len(names) != len(set(names)):
            raise ValueError("routing target names must be unique")
        if self.retry_max_delay_seconds < self.retry_base_delay_seconds:
            raise ValueError("retry_max_delay_seconds must be >= retry_base_delay_seconds")
        if self.semantic_mode != "off" and not self.semantic_exemplar_path:
            raise ValueError("semantic routing requires semantic_exemplar_path")
        if not 0 <= self.complexity_simple_max < self.complexity_moderate_max <= 1:
            raise ValueError("complexity thresholds must satisfy 0 <= simple < moderate <= 1")
        if self.complexity_mode != "off" and not self.complexity_tier_targets:
            raise ValueError("complexity routing requires tier target mappings")
        if self.complexity_estimator_enabled and self.complexity_estimator_target is None:
            raise ValueError("model-assisted complexity requires a dedicated estimator target")
        if (
            self.semantic_mode == "serve"
            and self.complexity_mode == "serve"
            and not self.complexity_require_semantic_match
        ):
            raise ValueError(
                "authoritative semantic and complexity routing must require joint agreement"
            )
        all_names = names + (
            [self.complexity_estimator_target.name]
            if self.complexity_estimator_target is not None
            and self.complexity_estimator_target.enabled
            else []
        )
        if len(all_names) != len(set(all_names)):
            raise ValueError("candidate and estimator routing target names must be unique")
        return self


__all__ = ["BaseRoutingConfig", "BaseRoutingTargetConfig"]
