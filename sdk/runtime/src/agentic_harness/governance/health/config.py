"""Health-owned configuration contracts."""

from __future__ import annotations

from pydantic import Field, model_validator

from agentic_harness.governance.health.contracts import ComponentKind, HealthFacet, HealthPolicy
from agentic_harness.shared.config.base import ConfigModel


def _default_required_facets_config() -> dict[str, list[str]]:
    policy = HealthPolicy()
    return {
        kind.value: sorted(facet.value for facet in facets)
        for kind, facets in policy.required_facets_by_kind.items()
    }


class BaseHealthConfig(ConfigModel):
    """Portable fleet-health inventory, persistence, and routing posture."""

    enabled: bool = True
    backend: str = Field(default="memory", pattern="^(memory|dynamodb)$")
    table_name: str | None = None
    application_id: str = "agentic-application"
    tenant_ref: str = "system"
    environment: str = "dev"
    account_id: str = Field(default="local", pattern=r"^(local|[0-9]{12})$")
    region: str = "local"
    namespace: str = "Agentic/Health"
    heartbeat_ttl_seconds: int = Field(default=180, ge=30, le=3600)
    heartbeat_interval_seconds: int = Field(default=60, ge=15, le=900)
    probe_interval_seconds: int = Field(default=60, ge=15, le=900)
    routing_mode: str = Field(default="observe", pattern="^(observe|enforce)$")
    bootstrap_grace_seconds: int = Field(default=300, ge=0, le=3600)
    expected_agents: list[str] = Field(default_factory=list)
    stream_heartbeat_seconds: int = Field(default=15, ge=5, le=120)
    application_signals_enabled: bool = True
    synthetics_enabled: bool = False
    synthetics_runtime_version: str = "syn-nodejs-puppeteer-17.0"
    agentcore_runtime_metrics_enabled: bool = True
    agentcore_active_session_quota: float | None = Field(default=None, gt=0)
    agentcore_active_session_quota_source: str | None = Field(
        default=None,
        pattern=r"^(config_override|service_quotas|aws_default_service_quota)$",
    )
    agentcore_usage_lookback_seconds: int = Field(default=3_900, ge=300, le=7_200)
    agentcore_usage_ttl_seconds: int = Field(default=3_900, ge=300, le=7_200)
    api_health_url: str | None = None
    oam_enabled: bool = False
    monitoring_account_id: str | None = Field(default=None, pattern=r"^[0-9]{12}$")
    oam_sink_ref: str | None = Field(default=None, min_length=1, max_length=512)
    route53_failover_enabled: bool = False
    route53_hosted_zone_id: str | None = None
    route53_record_name: str | None = None
    required_facets_by_kind: dict[str, list[str]] = Field(
        default_factory=_default_required_facets_config
    )

    @model_validator(mode="after")
    def validate_heartbeat_lease(self) -> BaseHealthConfig:
        if self.heartbeat_interval_seconds >= self.heartbeat_ttl_seconds:
            raise ValueError(
                "heartbeat_interval_seconds must be shorter than heartbeat_ttl_seconds"
            )
        if self.oam_enabled and not (self.monitoring_account_id and self.oam_sink_ref):
            raise ValueError(
                "monitoring_account_id and oam_sink_ref are required when OAM is enabled"
            )
        if self.route53_failover_enabled and not (
            self.route53_hosted_zone_id and self.route53_record_name
        ):
            raise ValueError("Route53 failover requires an owned hosted zone and record name")
        if self.api_health_url and not self.api_health_url.startswith("https://"):
            raise ValueError("api_health_url must use HTTPS")
        if not self.synthetics_runtime_version.startswith("syn-nodejs-"):
            raise ValueError("synthetics_runtime_version must pin a Node.js Synthetics runtime")
        for kind, facets in self.required_facets_by_kind.items():
            ComponentKind(kind)
            if not facets:
                raise ValueError(f"required facets for {kind!r} cannot be empty")
            for facet in facets:
                HealthFacet(facet)
        return self


__all__ = ["BaseHealthConfig"]
