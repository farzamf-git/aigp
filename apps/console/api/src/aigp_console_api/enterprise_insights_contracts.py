"""Authoritative, scoped enterprise operating evidence.

Configured intent, accepted allocation, runtime observations and cost settlement
are deliberately separate. These are Console projections, not new SDK owners.
"""
from __future__ import annotations

from decimal import Decimal
from typing import Literal

from pydantic import AwareDatetime, Field, model_validator

from agentic_harness.shared.contracts import ImmutableSchema
from aigp_console_api.budget_contracts import BudgetBalanceDetails
from aigp_console_api.contracts import Reference
from aigp_console_api.control_configuration_contracts import IdentityConfiguration
from aigp_console_api.onboarding.observation_contracts import RuntimeInfrastructureEvidence
from aigp_console_api.operations_contracts import AssetOwnership, ResourceInstance

AssetType = Literal[
    "application", "agent", "model", "model-alias", "tool", "contract",
    "configuration", "knowledge", "data", "gateway", "identity-provider",
    "shared-service", "runtime", "governance", "deployment", "boundary",
]
CostKind = Literal["reservation", "priced-usage", "shared-infrastructure", "billed", "unclassified"]


class EnterpriseAsset(ImmutableSchema):
    asset_ref: Reference
    asset_type: AssetType
    label: str = Field(min_length=1, max_length=512)
    binding_ref: Reference
    application_ref: Reference
    environment: Reference | None = None
    authority_scope_ref: Reference | None = None
    canonical_application_ref: Reference | None = None
    provider_binding_ref: Reference | None = None
    group_id: str
    registration_status: Literal["registered", "configured"]
    admission_status: Literal["unavailable", "quarantined", "active", "blocked", "draining", "retired"] = "unavailable"
    deployment_status: str = "unavailable"
    observed_health: str = "unknown"
    infrastructure_status: Literal["ready", "not-ready", "unavailable", "mismatched"] = "unavailable"
    source: Reference
    instance: ResourceInstance | None = None
    owner_ref: Reference | None = None
    ownership: AssetOwnership | None = None
    use_case_ref: Reference | None = None
    version: str | None = None
    lineage_refs: tuple[Reference, ...] = ()
    # Risk requires a separately attributed assessment; names cannot set it.
    risk: str | None = None
    risk_source: Reference | None = None
    risk_observed_at: AwareDatetime | None = None

    @model_validator(mode="after")
    def attributed_assessment(self):
        if any(value is not None for value in (self.risk, self.risk_source, self.risk_observed_at)) and not all(
            value is not None for value in (self.risk, self.risk_source, self.risk_observed_at)
        ):
            raise ValueError("Risk assessment requires its source and observation time")
        return self


class EnterpriseAssetEdge(ImmutableSchema):
    edge_ref: Reference
    source_asset_ref: Reference
    target_asset_ref: Reference
    relationship: Literal["contains", "requires", "calls", "deployed-as"]
    source: Reference
    evidence_refs: tuple[Reference, ...] = ()


class EnterpriseAssetCatalogue(ImmutableSchema):
    items: tuple[EnterpriseAsset, ...]
    edges: tuple[EnterpriseAssetEdge, ...]
    type_counts: dict[str, int]
    source: Reference
    counts_scope: Literal["returned-authorized-inventory"] = "returned-authorized-inventory"
    truncated: bool = False
    adapter_status: Literal["not-configured", "available", "unavailable"] = "not-configured"
    adapter_reason: str = "Only the authorized Console owner inventory is connected."


class AssetCatalogueEvidence(ImmutableSchema):
    """Approved registry adapter output for one exact authorized workspace."""
    application_ref: Reference
    environment: Reference
    items: tuple[EnterpriseAsset, ...] = Field(default=(), max_length=250)
    edges: tuple[EnterpriseAssetEdge, ...] = Field(default=(), max_length=500)
    source: Reference
    truncated: bool = False


class IdentityLayer(ImmutableSchema):
    layer: Literal["console-human", "workload", "delegated-end-user", "downstream-provider"]
    refs: tuple[Reference, ...] = ()
    status: Literal["configured", "unavailable"]
    source: Reference
    reason: str


class EffectiveConsoleGrant(ImmutableSchema):
    action: str
    application_ref: Reference
    environment: Reference | None = None
    allowed: bool
    source: Reference


class GovernedRoute(ImmutableSchema):
    route_ref: Reference
    application_ref: Reference
    environment: Reference | None = None
    source_ref: Reference
    target_ref: Reference
    boundary_ref: Reference | None = None
    authorization_action: Reference | None = None
    configuration_digest: str | None = None
    enforcement_status: Literal["configured", "observed", "unavailable"]
    source: Reference
    evidence_refs: tuple[Reference, ...] = ()


class EnterpriseAccess(ImmutableSchema):
    status: Literal["available", "not-authorized", "unavailable"]
    identity_layers: tuple[IdentityLayer, ...] = ()
    grants: tuple[EffectiveConsoleGrant, ...] = ()
    routes: tuple[GovernedRoute, ...] = ()
    identity: IdentityConfiguration | None = None
    reason: str
    # This view never establishes an application request's policy decision.
    evaluation_scope: Literal["console-current-principal-and-configured-routes"] = "console-current-principal-and-configured-routes"


class AttentionItem(ImmutableSchema):
    attention_ref: Reference
    resource_ref: Reference
    application_ref: Reference
    environment: Reference | None = None
    severity: Literal["critical", "warning", "info"]
    category: Literal["runtime", "health", "telemetry", "budget", "human-review", "policy"]
    reason: str
    next_path: str
    source: Reference
    observed_at: AwareDatetime | None = None
    expires_at: AwareDatetime | None = None


class EnterpriseAttention(ImmutableSchema):
    items: tuple[AttentionItem, ...]
    counts_by_severity: dict[str, int]
    source: Reference
    counts_scope: Literal["returned-authorized-inventory"] = "returned-authorized-inventory"


class LedgerCostObservation(ImmutableSchema):
    observation_ref: Reference
    resource_ref: Reference
    application_ref: Reference
    environment: Reference
    kind: CostKind
    amount: Decimal = Field(ge=0, allow_inf_nan=False)
    currency: str = Field(pattern=r"^[A-Z]{3}$")
    window_start: AwareDatetime
    window_end: AwareDatetime
    source: Reference
    observed_at: AwareDatetime
    expires_at: AwareDatetime
    coverage: Literal["complete", "partial", "unspecified"] = "unspecified"
    status: Literal["fresh", "stale"] = "fresh"
    price_version: str | None = None
    attribution_rule_ref: Reference | None = None
    trace_ref: Reference | None = None
    release_ref: Reference | None = None
    # A native ledger identity prevents repeated resource joins being additive.
    ledger_event_ref: Reference | None = None
    ledger_ref: Reference | None = None
    billing_class: Literal["application-usage", "validation-canary", "platform-overhead"] | None = None
    evidence_class: Literal["provider-live", "local-deterministic", "source-reviewed"] | None = None

    @model_validator(mode="after")
    def exact_observation(self):
        if self.window_end <= self.window_start or self.window_end > self.observed_at:
            raise ValueError("Cost windows must advance and finish by observation time")
        if self.expires_at <= self.observed_at:
            raise ValueError("Cost expiry must follow observation time")
        if bool(self.ledger_event_ref) != bool(self.ledger_ref):
            raise ValueError("Cost accounting identity requires both ledger and event references")
        if self.kind == "shared-infrastructure" and self.attribution_rule_ref is None:
            raise ValueError("Shared infrastructure amounts require an approved attribution rule")
        return self


class EnterpriseBudget(BudgetBalanceDetails):
    budget_ref: Reference
    application_ref: Reference
    environment: Reference | None = None
    scope: Literal["application", "tenant", "workload", "agent", "user", "workflow"]
    period: Literal["request", "workflow", "day", "month"]
    currency: str = Field(pattern=r"^[A-Z]{3}$")
    limit: Decimal = Field(gt=0, allow_inf_nan=False)
    reserved: Decimal | None = Field(default=None, ge=0, allow_inf_nan=False)
    usage: Decimal | None = Field(default=None, ge=0, allow_inf_nan=False)
    supported_actions: tuple[Literal["notify", "reject", "throttle", "fallback"], ...] = ()
    configured_action: Literal["notify", "reject", "throttle", "fallback"] | None = None
    status: Literal["configured-only", "observed", "stale"]
    source: Reference
    reason: str
    observed_at: AwareDatetime | None = None
    expires_at: AwareDatetime | None = None
    evidence_class: Literal["provider-live", "local-deterministic", "source-reviewed"] | None = None
    billing_class: Literal["application-usage", "validation-canary", "platform-overhead"] | None = None
    release_ref: Reference | None = None

    @model_validator(mode="after")
    def no_invented_enforcement(self):
        if len(self.supported_actions) != len(set(self.supported_actions)):
            raise ValueError("Supported budget actions must be unique")
        if self.configured_action and self.configured_action not in self.supported_actions:
            raise ValueError("A configured breach action must be supported by its adapter")
        if self.status == "configured-only" and any(value is not None for value in (
            self.reserved, self.usage, self.committed_balance, self.remaining_balance,
            self.uncertain_liability, self.priced_usage_estimate,
        )):
            raise ValueError("Configured budget intent cannot establish ledger balances")
        if self.status != "configured-only" and (
            self.observed_at is None or self.expires_at is None or self.expires_at <= self.observed_at
        ):
            raise ValueError("Observed budgets require an advancing freshness window")
        if self.window_start is not None and self.observed_at is not None and self.window_start > self.observed_at:
            raise ValueError("Budget accounting window cannot start after observation")
        return self


class FinOpsEvidence(ImmutableSchema):
    """Bounded return type for a deployment-approved, read-only ledger adapter."""
    application_ref: Reference
    environment: Reference
    items: tuple[LedgerCostObservation, ...] = Field(default=(), max_length=250)
    budgets: tuple[EnterpriseBudget, ...] = Field(default=(), max_length=250)
    source: Reference
    truncated: bool = False


class CostCategorySummary(ImmutableSchema):
    kind: CostKind
    currency: str | None = None
    amount: Decimal | None = Field(default=None, ge=0, allow_inf_nan=False)
    status: Literal["observed", "stale", "unavailable", "not-additive"]
    observation_count: int = Field(ge=0)
    reason: str


class EnterpriseFinOps(ImmutableSchema):
    items: tuple[LedgerCostObservation, ...]
    budgets: tuple[EnterpriseBudget, ...]
    categories: tuple[CostCategorySummary, ...]
    source: Reference
    reason: str
    truncated: bool = False
    # Overlapping scopes/categories are never presented as one invoice total.
    aggregation: Literal["separate-accounting-categories"] = "separate-accounting-categories"


class ConsumerOperationalMetric(ImmutableSchema):
    """Authoritative consumer measurement, separate from provider readiness."""
    measurement_ref: Reference
    resource_ref: Reference
    application_ref: Reference
    canonical_application_ref: Reference
    environment: Reference
    authority_scope_ref: Reference
    metric: Literal["requests", "errors", "duration", "tokens"]
    value: Decimal = Field(ge=0, allow_inf_nan=False)
    unit: Literal["Count", "Milliseconds"]
    statistic: Literal["Sum", "p95"]
    window_start: AwareDatetime
    window_end: AwareDatetime
    observed_at: AwareDatetime
    expires_at: AwareDatetime
    source: Reference
    evidence_class: Literal["provider-live", "local-deterministic", "source-reviewed"]
    billing_class: Literal["application-usage", "validation-canary", "platform-overhead"]
    status: Literal["fresh", "stale"]
    coverage: Literal["complete", "partial"]
    release_ref: Reference | None = None

    @model_validator(mode="after")
    def closed_measured_window(self):
        if (self.window_end <= self.window_start or self.window_end > self.observed_at
                or self.expires_at <= self.observed_at
                or (self.expires_at - self.observed_at).total_seconds() > 3600
                or (self.window_end - self.window_start).total_seconds() > 86400):
            raise ValueError("Consumer metric observation window is invalid")
        if (self.statistic, self.unit) != (("p95", "Milliseconds") if self.metric == "duration" else ("Sum", "Count")):
            raise ValueError("Consumer metric statistic/unit do not match its measurement")
        if self.metric != "duration" and self.value != self.value.to_integral_value():
            raise ValueError("Consumer counts must be integral measurements")
        return self


class ConsumerHealthObservation(ImmutableSchema):
    observation_ref: Reference
    resource_ref: Reference
    application_ref: Reference
    canonical_application_ref: Reference
    environment: Reference
    authority_scope_ref: Reference
    health: Literal["healthy", "degraded", "unhealthy"]
    reason_code: str = Field(pattern=r"^[A-Za-z][A-Za-z0-9_.:-]{0,127}$")
    source: Reference
    observed_at: AwareDatetime
    expires_at: AwareDatetime
    evidence_class: Literal["provider-live", "local-deterministic", "source-reviewed"]
    billing_class: Literal["application-usage", "validation-canary", "platform-overhead"]
    status: Literal["fresh", "stale"]
    release_ref: Reference | None = None

    @model_validator(mode="after")
    def advancing_health_window(self):
        if (self.expires_at <= self.observed_at
                or (self.expires_at - self.observed_at).total_seconds() > 3600):
            raise ValueError("Consumer health observation expiry must advance within the read bound")
        return self


class ConsumerOperationalEvidence(ImmutableSchema):
    application_ref: Reference
    environment: Reference
    metrics: tuple[ConsumerOperationalMetric, ...] = Field(default=(), max_length=250)
    health: tuple[ConsumerHealthObservation, ...] = Field(default=(), max_length=250)
    source: Reference
    truncated: bool = False


class EnterpriseInsights(ImmutableSchema):
    schema_version: Literal["aigp.enterprise-insights.v1"] = "aigp.enterprise-insights.v1"
    observed_at: AwareDatetime
    application_ref: Reference | None = None
    environment: Reference | None = None
    assets: EnterpriseAssetCatalogue
    access: EnterpriseAccess
    attention: EnterpriseAttention
    finops: EnterpriseFinOps
    runtime_infrastructure: tuple[RuntimeInfrastructureEvidence, ...] = ()
    consumer_operations: tuple[ConsumerOperationalEvidence, ...] = Field(default=(), max_length=1)
    consumer_operation_status: Literal["available", "not-configured", "not-authorized", "unavailable", "omitted"] = "not-configured"
