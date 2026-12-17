"""Owner-local configuration models for the Observability capability."""

from __future__ import annotations

from pydantic import Field, model_validator

from agentic_harness.shared.config.base import ConfigModel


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


__all__ = [
    "BaseAuditObservabilityConfig",
    "BaseAwsObservabilityConfig",
    "BaseJourneyObservabilityConfig",
    "BaseLogObservabilityConfig",
    "BaseMetricObservabilityConfig",
    "BaseObservabilityConfig",
    "BaseTracingObservabilityConfig",
]
