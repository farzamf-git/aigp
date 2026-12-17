"""Reusable feature configuration bases.

These models define portable configuration mechanisms and conservative library
defaults. Applications inherit them to choose an operating posture; reusable
packages must not decide that a particular application uses AgentCore, DynamoDB,
Temporal, an ALB, or enforced Gateway policy.
"""

from __future__ import annotations

import re
from datetime import date
from decimal import Decimal

from pydantic import Field, field_validator, model_validator

from agentic_harness.shared.config.base import ConfigModel
from agentic_harness.shared.identity.config import (
    BaseAuthConfig as BaseAuthConfig,
)
from agentic_harness.shared.identity.config import (
    BaseCognitoAuthConfig as BaseCognitoAuthConfig,
)
from agentic_harness.shared.identity.config import (
    BaseOidcAuthConfig as BaseOidcAuthConfig,
)
from agentic_harness.shared.identity.config import (
    BaseWorkloadAuthConfig as BaseWorkloadAuthConfig,
)


class BaseModelGuardrailConfig(ConfigModel):
    """Portable model-guardrail switch and resource reference."""

    enabled: bool = False
    id: str | None = None
    version: str = "1"
    trace: bool = False
    output_scope: str = Field(default="FULL", pattern="^(INTERVENTIONS|FULL)$")
    require_immutable_version: bool = True
    enforcement_scope: str = Field(
        default="application",
        pattern="^(application|account)$",
        description=(
            "Implemented deployment scope. Organization-wide enforcement is an "
            "AWS Organizations control and requires a separate injected "
            "organization-policy lifecycle adapter."
        ),
    )
    content_filter_tier: str = Field(
        default="CLASSIC",
        pattern="^(CLASSIC|STANDARD)$",
    )
    denied_topics_tier: str = Field(
        default="CLASSIC",
        pattern="^(CLASSIC|STANDARD)$",
    )
    content_input_modalities: list[str] = Field(
        default_factory=lambda: ["TEXT"],
    )
    content_output_modalities: list[str] = Field(
        default_factory=lambda: ["TEXT"],
    )
    content_input_action: str = Field(default="BLOCK", pattern="^(BLOCK|NONE)$")
    content_output_action: str = Field(default="BLOCK", pattern="^(BLOCK|NONE)$")
    content_input_enabled: bool = True
    content_output_enabled: bool = True
    cross_region_profile: str | None = None
    automated_reasoning_policy_arns: list[str] = Field(default_factory=list)
    account_enforcement_model_ids: list[str] = Field(default_factory=list)
    account_enforcement_config_id: str | None = None

    @model_validator(mode="after")
    def validate_current_bedrock_capabilities(self) -> BaseModelGuardrailConfig:
        modalities = {"TEXT", "IMAGE"}
        if not self.content_input_modalities or not self.content_output_modalities:
            raise ValueError("content filter modalities must not be empty")
        unknown = (
            set(self.content_input_modalities) | set(self.content_output_modalities)
        ) - modalities
        if unknown:
            raise ValueError("content filter modalities must be TEXT or IMAGE")
        if (
            "STANDARD" in {self.content_filter_tier, self.denied_topics_tier}
            and not self.cross_region_profile
        ):
            raise ValueError("STANDARD Bedrock Guardrail tiers require a cross_region_profile")
        if (
            self.enabled
            and self.enforcement_scope == "account"
            and not self.account_enforcement_model_ids
        ):
            raise ValueError("account enforcement requires explicit compatible model ids")
        return self


class BaseAgentCorePolicyGuardrailConfig(ConfigModel):
    """Portable managed guardrail-check controls for Gateway inference.

    This is deliberately independent from a deployed Bedrock Guardrail
    resource. ``native_policy`` lets AgentCore Policy call
    ``InvokeGuardrailChecks`` through its service integration when the target
    schema is translatable. ``inline_checks`` applies the same managed API at
    the authorized application inference boundary when Policy Authoring reports
    the connector schema as non-translatable. Exactly one backend owns the check.
    """

    enabled: bool = False
    backend: str = Field(
        default="native_policy",
        pattern=r"^(native_policy|inline_checks)$",
    )
    enforcement_mode: str = Field(
        default="LOG_ONLY",
        pattern=r"^(LOG_ONLY|ACTIVE)$",
    )
    require_discriminatory_probe: bool = True
    prompt_attack_threshold: float = Field(default=0.8, ge=0, le=1)
    content_threshold: float = Field(default=0.7, ge=0, le=1)
    sensitive_information_threshold: float = Field(default=0.2, ge=0, le=1)
    output_sensitive_information_enabled: bool = Field(
        default=True,
        description=(
            "Check model output for sensitive-information egress. Consumers whose "
            "authorized internal structured contracts intentionally carry regulated "
            "fields may disable this while retaining output content checks."
        ),
    )
    prompt_attack_categories: list[str] = Field(
        default_factory=lambda: [
            "JAILBREAK",
            "PROMPT_INJECTION",
            "PROMPT_LEAKAGE",
        ]
    )
    content_categories: list[str] = Field(
        default_factory=lambda: ["HATE", "INSULTS", "SEXUAL", "VIOLENCE", "MISCONDUCT"]
    )
    sensitive_information_entities: list[str] = Field(
        default_factory=lambda: [
            "EMAIL",
            "PHONE",
            "NAME",
            "ADDRESS",
            "US_SOCIAL_SECURITY_NUMBER",
        ]
    )

class BaseStorageConfig(ConfigModel):
    """Portable state/document storage selectors."""

    backend: str = "memory"
    dynamodb_table: str | None = None
    run_metrics_table: str | None = None
    document_backend: str = "local"
    document_bucket: str | None = None
    document_prefix: str = "incoming"
    document_kms_key_id: str | None = None


class BasePromptGovernanceConfig(ConfigModel):
    """Portable prompt-store and deterministic quality-policy settings."""

    backend: str = Field(default="local", pattern="^(local|s3)$")
    bucket: str | None = None
    prefix: str = "prompts"
    quality_enabled: bool = True
    max_total_tokens: int = Field(default=2_000, ge=1)
    max_section_tokens: int = Field(default=1_500, ge=1)
    max_negative_directives: int = Field(default=12, ge=0)
    max_repeated_instructions: int = Field(default=0, ge=0)
    max_conflicting_instructions: int = Field(default=0, ge=0)

    @model_validator(mode="after")
    def validate_prompt_backend(self) -> BasePromptGovernanceConfig:
        if self.backend == "s3" and not self.bucket:
            raise ValueError("prompt bucket is required when backend is s3")
        return self


class BaseTemporalConfig(ConfigModel):
    """Portable Temporal connection and security configuration."""

    address: str = "localhost:7233"
    namespace: str = "default"
    task_queue: str = "agentic-pipeline"
    workflow_name: str = "AgenticPipelineWorkflow"
    activity_timeout_seconds: int = 600
    activity_heartbeat_seconds: int = 60
    workflow_execution_timeout_seconds: int = 3600
    max_retry_attempts: int = 3
    max_concurrent_activities: int = 10
    tls_enabled: bool = False
    tls_server_name: str | None = None
    server_ca_secret: str | None = None
    client_cert_secret: str | None = None
    client_key_secret: str | None = None
    codec_enabled: bool = False
    codec_kms_key_id: str | None = None
    codec_key_secret: str | None = None
    worker_ecr_repo: str = "agentic-temporal-worker"
    auth_token_secret: str | None = None


class BaseJourneyObservabilityConfig(ConfigModel):
    """Portable journey-correlation behavior."""

    generate_opaque_ids: bool = True
    legacy_job_id_alias: bool = False


class BaseTracingObservabilityConfig(ConfigModel):
    """Portable tracing, sampling, and propagation controls."""

    head_sample_ratio: float = Field(default=1.0, ge=0.0, le=1.0)
    summary_index_ratio: float = Field(default=0.05, ge=0.0, le=1.0)
    sanitize_inbound_headers: bool = True
    baggage_allowlist: list[str] = Field(
        default_factory=lambda: [
            "agentic.journey_id",
            "session.id",
            "agentic.continuation_ref",
        ]
    )


class BaseLogObservabilityConfig(ConfigModel):
    """Portable log-governance controls."""

    application_retention_days: int = Field(default=90, ge=1, le=3653)
    security_retention_days: int = Field(default=365, ge=1, le=3653)
    evaluation_retention_days: int = Field(default=180, ge=1, le=3653)
    delivery_retention_days: int = Field(default=180, ge=1, le=3653)
    field_indexes_enabled: bool = True
    data_protection_enabled: bool = True


class BaseMetricObservabilityConfig(ConfigModel):
    """Portable custom-metric safety controls."""

    namespace: str = "Agentic/Application"
    max_dimensions: int = Field(default=8, ge=0, le=16)


class BaseAuditObservabilityConfig(ConfigModel):
    """Application-audit requirements adjacent to operational telemetry."""

    required: bool = True
    fail_closed_events: list[str] = Field(
        default_factory=lambda: [
            "authority.issued",
            "authority.revoked",
            "hitl.decision",
            "response.release",
        ]
    )


class BaseAwsObservabilityConfig(ConfigModel):
    """Optional AWS observability mechanism selectors."""

    transaction_search_enabled: bool = True
    application_signals_enabled: bool = True
    agentcore_observability_enabled: bool = True
    oam_enabled: bool = False
    monitoring_account_id: str | None = None
    cloudtrail_query_backend: str = Field(
        default="athena",
        pattern="^(athena|cloudtrail_lake)$",
    )
    allow_existing_cloudtrail_lake: bool = False

    @model_validator(mode="after")
    def validate_cloudtrail_query_backend(self) -> BaseAwsObservabilityConfig:
        if self.cloudtrail_query_backend == "cloudtrail_lake" and not (
            self.allow_existing_cloudtrail_lake
        ):
            raise ValueError(
                "cloudtrail_lake requires explicit existing-customer opt-in; "
                "use athena for the reusable default"
            )
        if self.oam_enabled and not self.monitoring_account_id:
            raise ValueError("monitoring_account_id is required when OAM is enabled")
        return self


class BaseObservabilityConfig(ConfigModel):
    """Portable identity-aware observability and infrastructure controls."""

    enabled: bool = True
    profile: str = Field(default="local", pattern="^(complete|sampled|local)$")
    service_name: str = "agentic-application"
    environment: str = "dev"
    journey: BaseJourneyObservabilityConfig = Field(default_factory=BaseJourneyObservabilityConfig)
    tracing: BaseTracingObservabilityConfig = Field(default_factory=BaseTracingObservabilityConfig)
    logs: BaseLogObservabilityConfig = Field(default_factory=BaseLogObservabilityConfig)
    metrics: BaseMetricObservabilityConfig = Field(default_factory=BaseMetricObservabilityConfig)
    audit: BaseAuditObservabilityConfig = Field(default_factory=BaseAuditObservabilityConfig)
    aws: BaseAwsObservabilityConfig = Field(default_factory=BaseAwsObservabilityConfig)
    alb_alarms_enabled: bool = False
    waf_alarms_enabled: bool = False

    @model_validator(mode="after")
    def validate_observability_profile(self) -> BaseObservabilityConfig:
        if self.profile == "complete" and self.tracing.head_sample_ratio != 1.0:
            raise ValueError("complete observability requires head_sample_ratio=1.0")
        return self


class BaseHealthConfig(ConfigModel):
    """Portable fleet-health inventory, persistence, and routing posture."""

    enabled: bool = True
    backend: str = Field(default="memory", pattern="^(memory|dynamodb)$")
    table_name: str | None = None
    environment: str = "dev"
    namespace: str = "Agentic/Health"
    heartbeat_ttl_seconds: int = Field(default=180, ge=30, le=3600)
    heartbeat_interval_seconds: int = Field(default=60, ge=15, le=900)
    probe_interval_seconds: int = Field(default=60, ge=15, le=900)
    routing_mode: str = Field(default="observe", pattern="^(observe|enforce)$")
    expected_agents: list[str] = Field(default_factory=list)
    stream_heartbeat_seconds: int = Field(default=15, ge=5, le=120)

    @model_validator(mode="after")
    def validate_heartbeat_lease(self) -> BaseHealthConfig:
        if self.heartbeat_interval_seconds >= self.heartbeat_ttl_seconds:
            raise ValueError(
                "heartbeat_interval_seconds must be shorter than heartbeat_ttl_seconds"
            )
        return self


class BaseMemoryConfig(ConfigModel):
    """Portable working/learning-memory selectors."""

    backend: str = "none"
    memory_id: str | None = None
    agent_memory_ids: dict[str, str] = Field(default_factory=dict)
    working_memory_id: str | None = None
    learning_memory_ids: dict[str, str] = Field(default_factory=dict)
    shared_memory_id: str | None = None
    enable_working_memory: bool = False
    enable_learning_writes: bool = False
    retrieval_mode: str = Field(default="off", pattern="^(off|shadow|advisory)$")
    top_k: int = Field(default=3, ge=1, le=100)
    enable_retrieval: bool = False
    prompt_cache_recall: bool = False
    ledger_backend: str = Field(default="none", pattern="^(none|memory|dynamodb)$")
    ledger_table: str = "agentic-memory-ledger"


class BaseCachingConfig(ConfigModel):
    """Portable exact, semantic, prompt, retrieval, and tool cache controls."""

    enabled: bool = False
    backend: str = Field(default="none", pattern="^(none|memory|dynamodb)$")
    namespace: str = "agentic-application"
    prompt_enabled: bool = True
    model_response_enabled: bool = False
    extraction_enabled: bool = False
    tool_results_enabled: bool = False
    retrieval_enabled: bool = False
    semantic_mode: str = Field(default="off", pattern="^(off|shadow|serve)$")
    semantic_endpoint: str | None = None
    semantic_index_name: str = "agentic-semantic-cache"
    semantic_embedding_model_id: str = "amazon.titan-embed-text-v2:0"
    semantic_dimensions: int = Field(default=1024, ge=1, le=8192)
    semantic_similarity_threshold: float = Field(default=0.92, ge=0, le=1)
    embedding_ttl_seconds: int = Field(default=86_400, ge=1)
    require_identity_scope: bool = True
    table_name: str | None = None
    hmac_secret_id: str | None = None


class BaseEvaluationConfig(ConfigModel):
    """Portable deterministic plus LLM-judge evaluation controls."""

    use_llm: bool = False
    block_on_high: bool = True


class BaseCdConfig(ConfigModel):
    """Portable governed-promotion controls above deployment mechanics."""

    enabled: bool = True
    environment: str = Field(default="dev", pattern="^(dev|test|staging|prod)$")
    source_environment: str = "ci"
    target_template: str = "infra/cloudformation/delivery/workload-release.yaml"
    require_manual_approval: bool = True
    require_signed_release: bool = True
    observation_seconds: int = Field(default=300, ge=0, le=86400)
    minimum_health_samples: int = Field(default=1, ge=1, le=100000)
    maximum_failed_health_samples: int = Field(default=0, ge=0, le=100000)


class BaseFinOpsConfig(ConfigModel):
    """Portable cost attribution, budget, and durable usage selectors."""

    enabled: bool = False
    enforcement_mode: str = Field(default="observe", pattern="^(observe|warn|enforce)$")
    ledger_backend: str = Field(default="memory", pattern="^(memory|dynamodb)$")
    usage_sink: str = Field(default="memory", pattern="^(memory|firehose|outbox)$")
    budget_table_name: str | None = None
    usage_firehose_name: str | None = None
    hmac_secret_id: str | None = None
    application: str = "agentic-application"
    environment: str = "dev"
    use_case: str = "agentic-workflow"
    cost_center: str | None = None
    business_unit: str | None = None
    policy_ref: str = "finops-policy@v1"
    currency: str = Field(default="USD", min_length=3, max_length=3)
    single_request_limit: Decimal = Field(default=Decimal("5"), gt=0)
    workflow_limit: Decimal = Field(default=Decimal("50"), gt=0)
    daily_limit: Decimal = Field(default=Decimal("500"), gt=0)
    monthly_limit: Decimal = Field(default=Decimal("10000"), gt=0)
    notify_ratio: Decimal = Field(default=Decimal("0.50"), ge=0, le=1)
    owner_alert_ratio: Decimal = Field(default=Decimal("0.70"), ge=0, le=1)
    degrade_ratio: Decimal = Field(default=Decimal("0.85"), ge=0, le=1)
    unknown_rate_reserve: Decimal = Field(default=Decimal("1"), gt=0)
    rate_card_version: str = "deployment-config@v1"
    rate_card_source: str = "deployment-configuration"
    rate_card_reviewed_on: date | None = None
    rate_card_max_age_days: int = Field(default=31, ge=1, le=366)
    rate_card: list[dict[str, str]] = Field(default_factory=list)

    @model_validator(mode="after")
    def validate_finops(self) -> BaseFinOpsConfig:
        if not self.notify_ratio <= self.owner_alert_ratio <= self.degrade_ratio:
            raise ValueError("FinOps ratios must be ordered notify <= owner <= degrade")
        if self.usage_sink == "outbox" and (
            self.ledger_backend != "dynamodb" or not self.budget_table_name
        ):
            raise ValueError("transactional usage outbox requires the DynamoDB budget ledger")
        return self


class BaseGatewayConfig(ConfigModel):
    """Portable AgentCore Gateway routing and policy controls."""

    enabled: bool = False
    gateway_url: str | None = None
    inference_endpoint: str | None = None
    policy_engine_arn: str | None = None
    gateway_arn: str | None = None
    workload_identity_directory_arn: str | None = None
    gateway_workload_identity_arn: str | None = None
    temporal_policy_enabled: bool = False
    session_budget_enabled: bool = True
    session_budget_backend: str = Field(
        default="native",
        pattern=r"^(native|host)$",
        description=(
            "Single enforcement owner for session budgets. Use native when the "
            "AgentCore action schema supports temporal aggregates; use host for "
            "authoritative durable-history enforcement when it does not."
        ),
    )
    session_budget_window: str = Field(default="1h", pattern=r"^[1-9][0-9]{0,3}[mh]$")
    session_decision_updates: int = Field(default=3, ge=1, le=100)
    policy_engine_mode: str = Field(default="LOG_ONLY", pattern=r"^(LOG_ONLY|ENFORCE)$")
    authorization_policy_mode: str = Field(
        default="LOG_ONLY",
        pattern=r"^(LOG_ONLY|ACTIVE)$",
    )
    iam_authorizer_mode: str = Field(
        default="AWS_IAM",
        pattern=r"^(AWS_IAM|AUTHENTICATE_ONLY)$",
    )
    downstream_authorization_enforced: bool = False
    authorization_boundary_ref: str | None = None
    policy_principal_id_patterns: list[str] = Field(default_factory=list)
    rate_limits_enabled: bool = True
    rate_limit_user_dimension: str = Field(
        default="$.context.jwt.sub",
        pattern=(
            r"^(\$\.context\.iam\.sourceIdentity|"
            r"\$\.context\.jwt\.[A-Za-z_][A-Za-z0-9_.-]{0,61}[A-Za-z0-9_])$"
        ),
    )
    source_identity_role_arn: str | None = None
    source_identity_role_name: str | None = None
    rate_limit_user_dimension_trusted: bool = False
    target_requests_per_minute: float = Field(default=600, gt=0, le=10_000_000)
    target_tokens_per_minute: float = Field(default=500_000, gt=0, le=10_000_000)
    agent_requests_per_minute: float = Field(default=180, gt=0, le=10_000_000)
    agent_tokens_per_minute: float = Field(default=200_000, gt=0, le=10_000_000)
    user_requests_per_minute: float = Field(default=120, gt=0, le=10_000_000)
    user_tokens_per_minute: float = Field(default=100_000, gt=0, le=10_000_000)
    request_interceptor_arn: str | None = None
    response_interceptor_arn: str | None = None
    interceptor_pass_request_headers: bool = False
    agentic_document_buckets: list[str] = Field(default_factory=list)

    @model_validator(mode="after")
    def validate_gateway_identity_controls(self) -> BaseGatewayConfig:
        if (
            self.rate_limits_enabled
            and self.rate_limit_user_dimension == "$.context.iam.sourceIdentity"
            and not (self.source_identity_role_arn or self.source_identity_role_name)
        ):
            raise ValueError(
                "sourceIdentity rate limiting requires an attributed STS caller-role ARN"
            )
        if self.iam_authorizer_mode == "AUTHENTICATE_ONLY":
            interceptor_enforces = bool(self.request_interceptor_arn)
            if not (interceptor_enforces or self.downstream_authorization_enforced):
                raise ValueError(
                    "AUTHENTICATE_ONLY requires a request interceptor or explicit "
                    "downstream authorization; typed native Policy cannot recover "
                    "a caller principal from authentication-only mode"
                )
            if self.policy_engine_arn and self.policy_engine_mode == "ENFORCE":
                raise ValueError(
                    "AUTHENTICATE_ONLY cannot use typed native Cedar enforcement; "
                    "use AWS_IAM/CUSTOM_JWT or a principal-agnostic policy adapter"
                )
        return self


class BaseRoutingTargetConfig(ConfigModel):
    """Portable governed model-target definition.

    References are deliberately opaque: their owning AIGP capabilities resolve
    and validate them at the application composition root.
    """

    name: str
    enabled: bool = True
    provider: str = Field(default="gateway", pattern="^(gateway|bedrock)$")
    invocation_mode: str = Field(
        default="gateway",
        pattern="^(gateway|direct_test_only)$",
    )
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
    credential_oauth_flow: str | None = Field(
        default=None,
        pattern="^(m2m|obo|user_federation)$",
    )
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
        if self.use_request_model == (self.model_id is not None):
            raise ValueError("set exactly one of use_request_model or model_id")
        if self.invocation_mode == "gateway":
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


class BaseHitlConfig(ConfigModel):
    """Portable human-review controls; product adapters own resource names."""

    enabled: bool = True
    review_table: str | None = None
    lease_seconds: int = Field(default=900, ge=30, le=86400)
    sla_seconds: int = Field(default=86400, ge=60, le=2_592_000)
    minimum_auth_strength: str | None = "mfa"
    max_auth_age_seconds: int = Field(default=900, ge=60, le=86400)
    require_separation_of_duties: bool = True
    required_approvals: int = Field(default=1, ge=1, le=10)
    queue_page_size: int = Field(default=50, ge=1, le=100)
    stream_event_batch_size: int = Field(default=100, ge=1, le=1000)
    stream_heartbeat_seconds: int = Field(default=5, ge=1, le=20)
    stream_connection_seconds: int = Field(default=20, ge=5, le=86400)
    stream_transport_timeout_seconds: int = Field(default=60, ge=6, le=86400)
    stream_reconnect_milliseconds: int = Field(default=1000, ge=100, le=10000)

    @model_validator(mode="after")
    def validate_stream_bounds(self) -> BaseHitlConfig:
        """Keep each application segment inside transport and authorization bounds."""

        if self.stream_connection_seconds <= self.stream_heartbeat_seconds:
            raise ValueError("stream_connection_seconds must exceed stream_heartbeat_seconds")
        if self.stream_connection_seconds >= self.stream_transport_timeout_seconds:
            raise ValueError(
                "stream_connection_seconds must be less than stream_transport_timeout_seconds"
            )
        if self.stream_connection_seconds >= self.max_auth_age_seconds:
            raise ValueError("stream_connection_seconds must be less than max_auth_age_seconds")
        return self


class BaseDeploymentSecurityConfig(ConfigModel):
    """Portable deployment-security feature switches."""

    api_host_enable_alb: bool = False
    api_host_enable_tls: bool = False
    api_host_enable_private_subnets: bool = False
    api_host_alb_deletion_protection: bool = False
    api_host_alb_prod_hardening: bool = False
    agentcore_runtime_vpc_enabled: bool = False
    application_signals_collector_image: str = Field(
        default="public.ecr.aws/cloudwatch-agent/cloudwatch-agent:1.300072.0b1766",
        min_length=1,
        max_length=512,
    )

    @field_validator("application_signals_collector_image")
    @classmethod
    def _collector_image_is_immutable(cls, value: str) -> str:
        image = value.strip()
        leaf = image.rsplit("/", 1)[-1]
        if "@sha256:" in leaf:
            _, digest = leaf.rsplit("@sha256:", 1)
            pinned = bool(re.fullmatch(r"[0-9a-f]{64}", digest))
        else:
            _, separator, tag = leaf.rpartition(":")
            pinned = bool(separator and re.fullmatch(r"[0-9]+(?:\.[0-9]+){2,}(?:b[0-9]+)?", tag))
        if not pinned:
            raise ValueError(
                "application_signals_collector_image must use a numeric version tag "
                "or complete sha256 digest"
            )
        return image


class PlatformFeatureSettings(ConfigModel):
    """Reusable root containing only portable feature sections."""

    auth: BaseAuthConfig = Field(default_factory=BaseAuthConfig)
    storage: BaseStorageConfig = Field(default_factory=BaseStorageConfig)
    temporal: BaseTemporalConfig = Field(default_factory=BaseTemporalConfig)
    observability: BaseObservabilityConfig = Field(default_factory=BaseObservabilityConfig)
    health: BaseHealthConfig = Field(default_factory=BaseHealthConfig)
    memory: BaseMemoryConfig = Field(default_factory=BaseMemoryConfig)
    gateway: BaseGatewayConfig = Field(default_factory=BaseGatewayConfig)
    routing: BaseRoutingConfig = Field(default_factory=BaseRoutingConfig)
    hitl: BaseHitlConfig = Field(default_factory=BaseHitlConfig)
    bedrock_guardrail: BaseModelGuardrailConfig = Field(default_factory=BaseModelGuardrailConfig)
    quality: BaseEvaluationConfig = Field(default_factory=BaseEvaluationConfig)
    cd: BaseCdConfig = Field(default_factory=BaseCdConfig)
    finops: BaseFinOpsConfig = Field(default_factory=BaseFinOpsConfig)
    deploy: BaseDeploymentSecurityConfig = Field(default_factory=BaseDeploymentSecurityConfig)
