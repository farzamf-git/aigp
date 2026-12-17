"""Immutable FinOps contracts shared by estimators, ledgers, and adapters."""

from __future__ import annotations

from datetime import UTC, date, datetime
from decimal import Decimal
from enum import StrEnum
from typing import Any
from uuid import uuid4

from pydantic import BaseModel, ConfigDict, Field, field_validator, model_validator


class ImmutableModel(BaseModel):
    """Strict immutable model used by the standalone reusable package."""

    model_config = ConfigDict(frozen=True, extra="forbid", str_strip_whitespace=True)


class UsageKind(StrEnum):
    MODEL = "model"
    TOOL = "tool"
    GATEWAY = "gateway"
    RUNTIME = "runtime"
    MEMORY = "memory"
    CACHE = "cache"
    RETRIEVAL = "retrieval"
    EVALUATION = "evaluation"


class PricingStatus(StrEnum):
    PRICED = "priced"
    PARTIAL = "partial"
    UNPRICED = "unpriced"


class BudgetWindow(StrEnum):
    WORKFLOW = "workflow"
    DAY = "day"
    MONTH = "month"


class BudgetScope(StrEnum):
    """Ordered ownership scopes charged by one atomic reservation."""

    ACCOUNT = "account"
    APPLICATION = "application"
    TENANT = "tenant"
    LOB = "lob"
    USE_CASE = "use_case"
    WORKLOAD = "workload"
    AGENT = "agent"
    USER = "user"
    SESSION = "session"
    WORKFLOW = "workflow"


# Counters for these scopes are shared by every application on one ledger table.
SHARED_BUDGET_SCOPES = frozenset({"account", "lob"})


class AgentCorePlatformVersion(StrEnum):
    """AgentCore Runtime platform generation, distinct from runtime versions."""

    V1 = "V1"
    V2 = "V2"


class AgentCoreComputeType(StrEnum):
    """AgentCore Runtime compute ownership boundary."""

    MICROVM = "microvm"
    INSTANCES = "instances"


class BudgetAction(StrEnum):
    ALLOW = "allow"
    NOTIFY = "notify"
    OWNER_ALERT = "owner_alert"
    DEGRADE = "degrade"
    DEFER = "defer"
    DENY = "deny"


class EnforcementMode(StrEnum):
    OBSERVE = "observe"
    WARN = "warn"
    ENFORCE = "enforce"


class ReservationStatus(StrEnum):
    RESERVED = "reserved"
    COMMITTED = "committed"
    RELEASED = "released"


class CostGranularity(StrEnum):
    DAILY = "DAILY"
    MONTHLY = "MONTHLY"
    HOURLY = "HOURLY"


class CostGroupType(StrEnum):
    DIMENSION = "DIMENSION"
    TAG = "TAG"
    COST_CATEGORY = "COST_CATEGORY"


class AllocationContext(ImmutableModel):
    """Reference-only cost ownership and end-to-end correlation context."""

    application: str = Field(min_length=1, max_length=128)
    environment: str = Field(min_length=1, max_length=64)
    use_case: str = Field(min_length=1, max_length=128)
    cost_center: str | None = Field(default=None, max_length=128)
    business_unit: str | None = Field(default=None, max_length=128)
    tenant_ref: str | None = Field(default=None, max_length=256)
    agent_ref: str | None = Field(default=None, max_length=256)
    workload_ref: str | None = Field(default=None, max_length=256)
    user_ref: str | None = Field(default=None, max_length=256)
    principal_ref: str | None = Field(default=None, max_length=256)
    workflow_ref: str | None = Field(default=None, max_length=256)
    target_ref: str | None = Field(default=None, max_length=256)
    model_ref: str | None = Field(default=None, max_length=256)
    contract_ref: str | None = Field(default=None, max_length=256)
    prompt_ref: str | None = Field(default=None, max_length=256)
    policy_ref: str | None = Field(default=None, max_length=256)
    trace_ref: str | None = Field(default=None, max_length=256)
    account_ref: str | None = Field(default=None, max_length=256)
    lob_ref: str | None = Field(default=None, max_length=256)
    session_ref: str | None = Field(default=None, max_length=256)

    @property
    def budget_subject_ref(self) -> str:
        """Return the narrowest trusted owner available for budget accounting."""

        return (
            self.user_ref
            or self.principal_ref
            or self.workload_ref
            or self.agent_ref
            or self.application
        )

    def budget_scope_refs(
        self,
        *,
        required: tuple[BudgetScope, ...] = (),
    ) -> tuple[BudgetScopeRef, ...]:
        """Return the canonical broad-to-narrow ownership hierarchy.

        Missing optional scopes are omitted. A production profile can require
        selected scopes and fail before any reservation is attempted.
        """

        values = {
            BudgetScope.ACCOUNT: self.account_ref,
            BudgetScope.APPLICATION: self.application,
            BudgetScope.TENANT: self.tenant_ref,
            BudgetScope.LOB: self.lob_ref,
            BudgetScope.USE_CASE: self.use_case,
            BudgetScope.WORKLOAD: self.workload_ref,
            BudgetScope.AGENT: self.agent_ref,
            BudgetScope.USER: self.user_ref or self.principal_ref,
            BudgetScope.SESSION: self.session_ref,
            BudgetScope.WORKFLOW: self.workflow_ref,
        }
        missing = [scope.value for scope in required if not values.get(scope)]
        if missing:
            raise ValueError("missing required FinOps ownership scopes: " + ", ".join(missing))
        return tuple(
            BudgetScopeRef(scope=scope, subject_ref=value)
            for scope, value in values.items()
            if value
        )

    def metric_dimensions(self) -> dict[str, str]:
        """Return bounded dimensions; never include caller/workflow/trace references."""

        values = {
            "application": self.application,
            "environment": self.environment,
            "use_case": self.use_case,
            "business_unit": self.business_unit,
        }
        return {key: value for key, value in values.items() if value}


class AgentCoreAttribution(ImmutableModel):
    """FinOps-owned AgentCore identifiers needed for usage attribution.

    Runtime, Harness, Orchestration, and Deployment own creation and lifecycle
    of these resources. FinOps only validates and records their stable
    identifiers so operational usage can be joined to AWS-observed telemetry
    and aggregate CUR 2.0 billing rows.
    """

    harness_arn: str | None = Field(default=None, max_length=2048)
    harness_version: str | None = Field(default=None, max_length=32)
    harness_endpoint: str | None = Field(default=None, max_length=256)
    aws_account_id: str | None = Field(default=None, pattern=r"^[0-9]{12}$")
    aws_region: str | None = Field(
        default=None,
        pattern=r"^[a-z]{2}(?:-gov)?-[a-z]+-[0-9]$",
    )
    runtime_arn: str | None = Field(default=None, max_length=2048)
    runtime_version: str | None = Field(default=None, max_length=32)
    runtime_endpoint: str | None = Field(default=None, max_length=256)
    platform_version: AgentCorePlatformVersion | None = None
    compute_type: AgentCoreComputeType | None = None
    capacity_provider_ref: str | None = Field(default=None, max_length=2048)
    instance_type: str | None = Field(default=None, max_length=256)
    configured_vcpu: Decimal | None = Field(default=None, gt=0)
    configured_memory_gb: Decimal | None = Field(default=None, gt=0)

    @model_validator(mode="after")
    def validate_runtime_shape(self) -> AgentCoreAttribution:
        deployment_fields = (
            self.runtime_version,
            self.runtime_endpoint,
            self.platform_version,
            self.compute_type,
        )
        if any(deployment_fields) and not (self.runtime_arn and all(deployment_fields)):
            raise ValueError(
                "enriched AgentCore runtime attribution requires ARN, version, "
                "endpoint, platform version, and compute type"
            )
        instance_shape = (
            self.capacity_provider_ref,
            self.instance_type,
            self.configured_vcpu,
            self.configured_memory_gb,
        )
        if self.compute_type is AgentCoreComputeType.MICROVM and any(instance_shape):
            raise ValueError(
                "AgentCore Runtime microVM attribution must use observed actual "
                "consumption, not a configured instance shape"
            )
        if (
            self.platform_version is AgentCorePlatformVersion.V2
            and self.compute_type is not AgentCoreComputeType.MICROVM
        ):
            raise ValueError("AgentCore Runtime V2 attribution requires microVM compute")
        if self.compute_type is AgentCoreComputeType.INSTANCES and not all(instance_shape):
            raise ValueError(
                "AgentCore Runtime Instances attribution requires capacity "
                "provider, instance type, configured vCPU, and configured memory GB"
            )
        if any(instance_shape) and self.compute_type is None:
            raise ValueError(
                "AgentCore configured compute shape requires Runtime Instances attribution"
            )
        harness_fields = (
            self.harness_arn,
            self.harness_version,
            self.harness_endpoint,
        )
        if any(harness_fields) and not all(harness_fields):
            raise ValueError("AgentCore Harness attribution requires ARN, version, and endpoint")
        return self

    def pricing_dimensions(self) -> dict[str, str]:
        """Return low-cardinality dimensions used for exact rate selection."""

        values = {
            "platform_version": self.platform_version.value if self.platform_version else None,
            "compute_type": self.compute_type.value if self.compute_type else None,
        }
        if self.compute_type is AgentCoreComputeType.INSTANCES:
            values.update(
                {
                    "capacity_provider_ref": self.capacity_provider_ref,
                    "instance_type": self.instance_type,
                    "configured_vcpu": format(self.configured_vcpu.normalize(), "f")
                    if self.configured_vcpu is not None
                    else None,
                    "configured_memory_gb": format(self.configured_memory_gb.normalize(), "f")
                    if self.configured_memory_gb is not None
                    else None,
                }
            )
        return {key: value for key, value in values.items() if value is not None}

    def cost_allocation_dimensions(self) -> dict[str, str]:
        """Return stable, low-cardinality AgentCore cost-allocation labels.

        Resource ARNs remain first-class fields on usage facts and CUR rows.
        They are intentionally not copied into tag values.
        """

        values = {
            "harness-version": self.harness_version,
            "harness-endpoint": self.harness_endpoint,
            "runtime-version": self.runtime_version,
            "runtime-endpoint": self.runtime_endpoint,
            "platform-version": (self.platform_version.value if self.platform_version else None),
            "compute-type": self.compute_type.value if self.compute_type else None,
            "instance-type": self.instance_type,
        }
        return {key: value for key, value in values.items() if value is not None}


class RateCardLine(ImmutableModel):
    """One exact rate for a service operation and usage unit."""

    service: str = Field(min_length=1, max_length=128)
    operation: str = Field(min_length=1, max_length=128)
    unit: str = Field(min_length=1, max_length=128)
    price_per_unit: Decimal = Field(ge=0)
    unit_size: Decimal = Field(default=Decimal("1"), gt=0)
    resource_ref: str | None = Field(default=None, max_length=512)
    dimensions: dict[str, str] = Field(default_factory=dict)

    @field_validator("dimensions")
    @classmethod
    def validate_dimensions(cls, value: dict[str, str]) -> dict[str, str]:
        for key, dimension in value.items():
            if not key or len(key) > 128 or not dimension or len(dimension) > 256:
                raise ValueError("rate-card dimensions must contain bounded key/value pairs")
        return value


class RateCardSnapshot(ImmutableModel):
    """Versioned rates loaded out of band; never fetched in a request path."""

    version: str = Field(min_length=1, max_length=128)
    currency: str = Field(default="USD", min_length=3, max_length=3)
    effective_at: datetime = Field(default_factory=lambda: datetime.now(UTC))
    source: str = Field(default="configuration", min_length=1, max_length=256)
    lines: tuple[RateCardLine, ...] = ()

    def line_for(
        self,
        *,
        service: str,
        operation: str,
        unit: str,
        resource_ref: str | None,
        dimensions: dict[str, str] | None = None,
        require_exact_dimensions: bool = False,
    ) -> RateCardLine | None:
        """Return the most-specific matching line."""

        requested_dimensions = dimensions or {}
        if require_exact_dimensions and not requested_dimensions:
            return None
        exact = None
        generic = None
        for line in self.lines:
            if line.service != service or line.operation != operation or line.unit != unit:
                continue
            if line.dimensions != requested_dimensions:
                continue
            if line.resource_ref == resource_ref and resource_ref is not None:
                exact = line
                break
            if line.resource_ref is None:
                generic = line
        return exact or generic


class SignedRateCardArtifact(ImmutableModel):
    """Detached KMS signature and freshness envelope for one rate snapshot."""

    snapshot: RateCardSnapshot
    payload_sha256: str = Field(pattern=r"^[0-9a-f]{64}$")
    signature_b64: str = Field(min_length=1, max_length=8192)
    signing_key_ref: str = Field(min_length=1, max_length=2048)
    signing_algorithm: str = Field(
        default="RSASSA_PSS_SHA_256",
        min_length=1,
        max_length=64,
    )
    issued_at: datetime
    expires_at: datetime

    @model_validator(mode="after")
    def validate_lifetime(self) -> SignedRateCardArtifact:
        if self.issued_at.tzinfo is None or self.expires_at.tzinfo is None:
            raise ValueError("signed rate-card timestamps must be timezone-aware")
        if self.expires_at <= self.issued_at:
            raise ValueError("signed rate card must expire after it is issued")
        return self


class CostEstimate(ImmutableModel):
    """Deterministically calculated cost and its pricing completeness."""

    amount: Decimal = Field(ge=0)
    currency: str = Field(default="USD", min_length=3, max_length=3)
    pricing_status: PricingStatus = PricingStatus.PRICED
    rate_card_version: str = Field(min_length=1, max_length=128)
    unpriced_units: tuple[str, ...] = ()


class UsageEvent(ImmutableModel):
    """Durable, content-free financial fact correlated with a request trace."""

    event_id: str = Field(default_factory=lambda: str(uuid4()), min_length=1, max_length=128)
    occurred_at: datetime = Field(default_factory=lambda: datetime.now(UTC))
    kind: UsageKind
    service: str = Field(min_length=1, max_length=128)
    operation: str = Field(min_length=1, max_length=128)
    resource_ref: str | None = Field(default=None, max_length=512)
    invocation_ref: str | None = Field(default=None, max_length=256)
    provider_request_ref: str | None = Field(default=None, max_length=256)
    agentcore: AgentCoreAttribution | None = None
    quantities: dict[str, Decimal] = Field(default_factory=dict)
    estimate: CostEstimate
    allocation: AllocationContext
    outcome: str = Field(default="success", min_length=1, max_length=64)
    attributes: dict[str, str | int | bool] = Field(default_factory=dict)

    @field_validator("quantities")
    @classmethod
    def validate_quantities(cls, value: dict[str, Decimal]) -> dict[str, Decimal]:
        for unit, quantity in value.items():
            if not unit or len(unit) > 128:
                raise ValueError("usage unit names must contain 1-128 characters")
            if quantity < 0 or not quantity.is_finite():
                raise ValueError("usage quantities must be finite and non-negative")
        return value


# A level's breach action: refuse is the ledger hold, throttle and warn are signals.
BREACH_ACTIONS = frozenset({"deny", "degrade", "notify"})


class BudgetLimit(ImmutableModel):
    scope: BudgetScope = BudgetScope.WORKFLOW
    window: BudgetWindow
    amount: Decimal = Field(gt=0)
    on_breach: BudgetAction = BudgetAction.DENY

    @model_validator(mode="after")
    def validate_breach(self) -> BudgetLimit:
        if self.on_breach.value not in BREACH_ACTIONS:
            raise ValueError("a budget limit breaches to deny, degrade or notify")
        return self


class BudgetPolicy(ImmutableModel):
    """Budget limits and the action ladder for one cost profile."""

    ref: str = Field(min_length=1, max_length=256)
    currency: str = Field(default="USD", min_length=3, max_length=3)
    mode: EnforcementMode = EnforcementMode.OBSERVE
    single_request_limit: Decimal = Field(gt=0)
    limits: tuple[BudgetLimit, ...] = ()
    notify_ratio: Decimal = Field(default=Decimal("0.50"), ge=0, le=1)
    owner_alert_ratio: Decimal = Field(default=Decimal("0.70"), ge=0, le=1)
    degrade_ratio: Decimal = Field(default=Decimal("0.85"), ge=0, le=1)
    unknown_rate_reserve: Decimal = Field(default=Decimal("1.00"), gt=0)
    critical_workload: bool = False
    required_scopes: tuple[BudgetScope, ...] = ()

    @model_validator(mode="after")
    def validate_threshold_order(self) -> BudgetPolicy:
        if not self.notify_ratio <= self.owner_alert_ratio <= self.degrade_ratio:
            raise ValueError("budget ratios must be ordered notify <= owner <= degrade")
        dimensions = [(limit.scope, limit.window) for limit in self.limits]
        if len(dimensions) != len(set(dimensions)):
            raise ValueError("budget policy may define each scope/window only once")
        if len(self.required_scopes) != len(set(self.required_scopes)):
            raise ValueError("required budget scopes may not contain duplicates")
        return self


class BudgetWindowRef(ImmutableModel):
    scope: BudgetScope = BudgetScope.WORKFLOW
    subject_ref: str | None = Field(default=None, min_length=1, max_length=256)
    window: BudgetWindow
    key: str = Field(min_length=1, max_length=256)
    limit: Decimal = Field(gt=0)
    on_breach: BudgetAction = BudgetAction.DENY

    @property
    def enforced(self) -> bool:
        """Only a deny level refuses the hold; degrade and notify levels still hold."""

        return self.on_breach is BudgetAction.DENY


class BudgetScopeRef(ImmutableModel):
    """One trusted owner in a broad-to-narrow reservation hierarchy."""

    scope: BudgetScope
    subject_ref: str = Field(min_length=1, max_length=256)


class ReservationRequest(ImmutableModel):
    reservation_id: str = Field(default_factory=lambda: str(uuid4()), min_length=1, max_length=128)
    subject_ref: str = Field(min_length=1, max_length=256)
    amount: Decimal = Field(gt=0)
    currency: str = Field(default="USD", min_length=3, max_length=3)
    windows: tuple[BudgetWindowRef, ...]
    scope_refs: tuple[BudgetScopeRef, ...] = ()
    allocation: AllocationContext
    estimate: CostEstimate
    expires_at: datetime | None = None
    correlation_ref: str | None = Field(default=None, min_length=1, max_length=256)
    # Join keys only (the conversation and the W3C trace), never an owner: they select no budget window.
    session_id: str | None = Field(default=None, min_length=1, max_length=256)
    trace_id: str | None = Field(default=None, min_length=1, max_length=256)

    @model_validator(mode="after")
    def validate_hierarchy(self) -> ReservationRequest:
        if self.expires_at is not None and self.expires_at.tzinfo is None:
            raise ValueError("reservation expiry must be timezone-aware")
        refs = self.scope_refs or (
            BudgetScopeRef(scope=BudgetScope.WORKFLOW, subject_ref=self.subject_ref),
        )
        scopes = [ref.scope for ref in refs]
        if len(scopes) != len(set(scopes)):
            raise ValueError("reservation scope hierarchy may contain each scope once")
        return self


class CostReservation(ImmutableModel):
    reservation_id: str = Field(min_length=1, max_length=128)
    subject_ref: str = Field(min_length=1, max_length=256)
    amount: Decimal = Field(gt=0)
    currency: str = Field(min_length=3, max_length=3)
    windows: tuple[BudgetWindowRef, ...]
    scope_refs: tuple[BudgetScopeRef, ...] = ()
    allocation: AllocationContext
    estimate: CostEstimate
    status: ReservationStatus = ReservationStatus.RESERVED
    created_at: datetime = Field(default_factory=lambda: datetime.now(UTC))


class BudgetSnapshot(ImmutableModel):
    scope: BudgetScope = BudgetScope.WORKFLOW
    subject_ref: str
    window_key: str
    limit: Decimal = Field(gt=0)
    reserved: Decimal = Field(default=Decimal("0"), ge=0)
    spent: Decimal = Field(default=Decimal("0"), ge=0)

    @property
    def projected(self) -> Decimal:
        return self.reserved + self.spent


class BudgetDecision(ImmutableModel):
    allowed: bool
    action: BudgetAction
    enforced: bool
    reason: str
    estimate: CostEstimate
    reservation: CostReservation | None = None
    maximum_ratio: Decimal = Field(default=Decimal("0"), ge=0)


class SharedAllocationRule(ImmutableModel):
    """A versioned driver for splitting one shared amount."""

    ref: str = Field(min_length=1, max_length=256)
    weights: dict[str, Decimal]

    @field_validator("weights")
    @classmethod
    def validate_weights(cls, value: dict[str, Decimal]) -> dict[str, Decimal]:
        if not value or any(weight <= 0 or not weight.is_finite() for weight in value.values()):
            raise ValueError("allocation weights must be finite and positive")
        return value


class AllocationResult(ImmutableModel):
    rule_ref: str
    total: Decimal = Field(ge=0)
    allocations: dict[str, Decimal]
    remainder_owner: str


class CostGroupBy(ImmutableModel):
    """One Cost Explorer grouping dimension."""

    kind: CostGroupType
    key: str = Field(min_length=1, max_length=1024)


class CostQuery(ImmutableModel):
    """Provider-neutral request for billed AWS cost totals.

    ``end`` is exclusive, matching AWS Cost Explorer. A maximum of two groups
    is accepted because that is the provider limit.
    """

    start: date
    end: date
    granularity: CostGranularity = CostGranularity.MONTHLY
    metric: str = Field(default="UnblendedCost", min_length=1, max_length=64)
    group_by: tuple[CostGroupBy, ...] = ()
    filter_expression: dict[str, Any] | None = None
    billing_view_arn: str | None = Field(default=None, min_length=20, max_length=2048)
    exclude_credits_and_refunds: bool = True

    @model_validator(mode="after")
    def validate_query(self) -> CostQuery:
        if self.end <= self.start:
            raise ValueError("cost query end must be after start and is exclusive")
        if len(self.group_by) > 2:
            raise ValueError("Cost Explorer supports at most two groupings")
        return self


class CostGroupTotal(ImmutableModel):
    """One deterministic billed total for a period/group tuple."""

    period_start: date
    period_end: date
    keys: tuple[str, ...] = ()
    amount: Decimal
    unit: str = Field(min_length=1, max_length=16)


class CostReport(ImmutableModel):
    """Normalized grouped rows plus totals calculated from those rows."""

    query: CostQuery
    rows: tuple[CostGroupTotal, ...]
    totals_by_period: dict[str, Decimal]
    unit: str
    estimated: bool = False


class AwsBudgetDefinition(ImmutableModel):
    """Portable monthly AWS cost-budget definition."""

    name: str = Field(min_length=1, max_length=100)
    amount: Decimal = Field(gt=0)
    currency: str = Field(default="USD", min_length=3, max_length=3)
    billing_view_arn: str | None = Field(default=None, min_length=20, max_length=2048)
    cost_filters: dict[str, tuple[str, ...]] = Field(default_factory=dict)
    filter_expression: dict[str, Any] | None = None
    metrics: tuple[str, ...] = ()
    allow_limit_update: bool = False

    @model_validator(mode="after")
    def validate_filter_family(self) -> AwsBudgetDefinition:
        legacy = bool(self.cost_filters)
        modern = self.filter_expression is not None or bool(self.metrics)
        if legacy and modern:
            raise ValueError(
                "AWS Budgets requires either legacy cost_filters or "
                "filter_expression plus metrics, never both"
            )
        if legacy:
            raise ValueError(
                "deprecated AWS Budgets cost_filters cannot create a valid budget "
                "without CostTypes; use filter_expression plus metrics"
            )
        if modern and (self.filter_expression is None or len(self.metrics) != 1):
            raise ValueError(
                "AWS Budgets modern filters require filter_expression and exactly one metric"
            )
        valid_metrics = {
            "BlendedCost",
            "UnblendedCost",
            "AmortizedCost",
            "NetUnblendedCost",
            "NetAmortizedCost",
            "UsageQuantity",
            "NormalizedUsageAmount",
            "Hours",
        }
        if invalid := set(self.metrics) - valid_metrics:
            raise ValueError(f"unsupported AWS Budgets metrics: {', '.join(sorted(invalid))}")
        return self


class AwsBudgetStatus(ImmutableModel):
    """Normalized AWS Budgets health and spend state."""

    name: str
    limit: Decimal
    actual: Decimal
    forecast: Decimal | None = None
    currency: str
    health_status: str | None = None
    health_reason: str | None = None


class BillingReconciliation(ImmutableModel):
    """Deterministic estimate-versus-billed comparison."""

    estimated: Decimal
    billed: Decimal
    variance: Decimal
    variance_ratio: Decimal | None
    currency: str


class CurReconciliationQuery(ImmutableModel):
    """Authoritative CUR 2.0 query grain for application reconciliation.

    A resource tag is optional because the Bedrock Mantle account default
    project cannot be tagged. In that case callers must scope by the exact
    billed resource and one or more invoking IAM principals instead.
    """

    database: str = Field(min_length=1, max_length=255)
    table: str = Field(default="cur2_data", min_length=1, max_length=255)
    workgroup: str = Field(min_length=1, max_length=128)
    output_location: str = Field(pattern=r"^s3://")
    expected_bucket_owner: str = Field(pattern=r"^[0-9]{12}$")
    start: date
    end: date
    application_tag_key: str = Field(default="project", min_length=1, max_length=128)
    application_tag_value: str | None = Field(default=None, min_length=1, max_length=256)
    product_codes: tuple[str, ...] = ()
    attribution_resource_ref: str | None = Field(default=None, max_length=512)
    inference_profile_ref: str | None = Field(default=None, max_length=512)
    attribution_principal_arns: tuple[str, ...] = ()

    @model_validator(mode="after")
    def validate_period(self) -> CurReconciliationQuery:
        if self.end <= self.start:
            raise ValueError("CUR reconciliation end must be after start")
        if any(not code or len(code) > 128 for code in self.product_codes):
            raise ValueError("CUR product codes must contain bounded non-empty values")
        if self.attribution_resource_ref and self.inference_profile_ref:
            raise ValueError(
                "use attribution_resource_ref; inference_profile_ref is a compatibility alias"
            )
        if any(
            not value.startswith("arn:") or len(value) > 2048
            for value in self.attribution_principal_arns
        ):
            raise ValueError("CUR attribution principals must be bounded AWS ARNs")
        resource_ref = self.attribution_resource_ref or self.inference_profile_ref
        if self.application_tag_value is None and (
            resource_ref is None or not self.attribution_principal_arns
        ):
            raise ValueError(
                "untagged CUR reconciliation requires an exact resource and IAM principal"
            )
        return self


class CurReconciliationRow(ImmutableModel):
    """Invoice-authoritative dollars at resource/usage-type/day grain."""

    usage_date: date
    usage_account_id: str = Field(pattern=r"^[0-9]{12}$")
    region: str = Field(min_length=1, max_length=64)
    resource_ref: str
    usage_type: str
    operation: str
    billed_amount: Decimal
    usage_amount: Decimal
    currency: str = "USD"
    iam_principal_ref: str | None = Field(default=None, max_length=256)

    @property
    def model_ref(self) -> str:
        """Compatibility alias for model-only reconciliation callers."""

        return self.resource_ref


class InvocationUsageRecord(ImmutableModel):
    """Per-request operational tokens captured from Bedrock invocation logs."""

    invocation_ref: str = Field(min_length=1, max_length=256)
    occurred_at: datetime
    model_ref: str = Field(min_length=1, max_length=512)
    operation: str = Field(min_length=1, max_length=128)
    input_tokens: Decimal = Field(default=Decimal("0"), ge=0)
    output_tokens: Decimal = Field(default=Decimal("0"), ge=0)
    cache_read_input_tokens: Decimal = Field(default=Decimal("0"), ge=0)
    cache_write_input_tokens: Decimal = Field(default=Decimal("0"), ge=0)
    allocation: AllocationContext
    agentcore: AgentCoreAttribution | None = None


class ReconciliationSummary(ImmutableModel):
    """Local estimate versus AWS-observed and billed totals."""

    local_estimate: Decimal = Field(ge=0)
    observed_estimate: Decimal = Field(ge=0)
    billed_amount: Decimal = Field(ge=0)
    estimate_to_observed_variance: Decimal
    observed_to_billed_variance: Decimal
    local_event_count: int = Field(default=0, ge=0)
    invocation_record_count: int = Field(default=0, ge=0)
    billed_row_count: int = Field(default=0, ge=0)
    matched_invocation_count: int = Field(default=0, ge=0)
    missing_local_invocation_refs: tuple[str, ...] = ()
    missing_observed_invocation_refs: tuple[str, ...] = ()
    observed_input_tokens: Decimal = Field(default=Decimal("0"), ge=0)
    observed_output_tokens: Decimal = Field(default=Decimal("0"), ge=0)
    observed_cache_read_input_tokens: Decimal = Field(default=Decimal("0"), ge=0)
    observed_cache_write_input_tokens: Decimal = Field(default=Decimal("0"), ge=0)
    currency: str = "USD"
    authoritative_source: str = "CUR 2.0"
    join_grain: str = "usage-account/region/date/resource/operation/usage-type"


def model_dump_json_safe(model: BaseModel) -> dict[str, Any]:
    """Return JSON-compatible values with decimal precision preserved as strings."""

    return model.model_dump(mode="json", round_trip=True)
