"""Immutable health vocabulary owned by the Health capability."""

from __future__ import annotations

from datetime import UTC, datetime
from enum import StrEnum
from typing import Any

from pydantic import Field, field_validator, model_validator

from agentic_harness.shared.contracts import ImmutableSchema


class HealthStatus(StrEnum):
    HEALTHY = "healthy"
    DEGRADED = "degraded"
    UNHEALTHY = "unhealthy"
    UNKNOWN = "unknown"
    DRAINING = "draining"
    BUSY = "busy"


class HealthFacet(StrEnum):
    LIVENESS = "liveness"
    READINESS = "readiness"
    REACHABILITY = "reachability"
    DEPENDENCIES = "dependencies"
    RELIABILITY = "reliability"
    LATENCY = "latency"
    SATURATION = "saturation"
    UTILIZATION = "utilization"
    DURABILITY = "durability"
    QUALITY = "quality"
    MEMORY = "memory"
    CACHE = "cache"
    GOVERNANCE = "governance"
    FINOPS = "finops"
    PLATFORM = "platform"


class ComponentKind(StrEnum):
    AGENT = "agent"
    RUNTIME = "runtime"
    GATEWAY = "gateway"
    GATEWAY_TARGET = "gateway_target"
    TOOL = "tool"
    API = "api"
    MCP_SERVER = "mcp_server"
    WORKER = "worker"
    DEPENDENCY = "dependency"
    AGENTCORE_HARNESS = "agentcore_harness"
    RUNTIME_INSTANCE = "runtime_instance"
    CAPACITY_PROVIDER = "capacity_provider"


class DependencyCriticality(StrEnum):
    CRITICAL = "critical"
    OPTIONAL = "optional"


class HealthProducerKind(StrEnum):
    """Bounded producer families with an explicit facet contract."""

    CUSTOM = "custom"
    RUNTIME_SELF = "runtime_self"
    EXTERNAL_PROBE = "external_probe"
    ROUTING_PASSIVE = "routing_passive"
    DURABLE = "durable"
    EVALUATION = "evaluation"
    FINOPS = "finops"
    AGENTCORE_CONTROL = "agentcore_control"
    AWS_HEALTH = "aws_health"
    CLOUDTRAIL = "cloudtrail"
    AWS_OBSERVABILITY = "aws_observability"


class RuntimePlatformVersion(StrEnum):
    """AgentCore Runtime platform versions have different lifecycle semantics."""

    V1 = "V1"
    V2 = "V2"


class RuntimeComputeType(StrEnum):
    MICROVM = "microvm"
    INSTANCES = "instances"


def _default_required_facets() -> dict[ComponentKind, frozenset[HealthFacet]]:
    """Return the minimum evidence needed for each supported component kind."""

    return {
        ComponentKind.AGENT: frozenset(
            {
                HealthFacet.LIVENESS,
                HealthFacet.READINESS,
                HealthFacet.REACHABILITY,
            }
        ),
        ComponentKind.RUNTIME: frozenset({HealthFacet.PLATFORM}),
        ComponentKind.GATEWAY: frozenset({HealthFacet.REACHABILITY}),
        ComponentKind.GATEWAY_TARGET: frozenset({HealthFacet.REACHABILITY}),
        ComponentKind.TOOL: frozenset({HealthFacet.REACHABILITY}),
        ComponentKind.API: frozenset({HealthFacet.REACHABILITY}),
        ComponentKind.MCP_SERVER: frozenset({HealthFacet.REACHABILITY}),
        ComponentKind.WORKER: frozenset({HealthFacet.READINESS}),
        ComponentKind.DEPENDENCY: frozenset({HealthFacet.DEPENDENCIES}),
        ComponentKind.AGENTCORE_HARNESS: frozenset({HealthFacet.PLATFORM}),
        ComponentKind.RUNTIME_INSTANCE: frozenset({HealthFacet.PLATFORM}),
        ComponentKind.CAPACITY_PROVIDER: frozenset({HealthFacet.PLATFORM}),
    }


class HealthScope(ImmutableSchema):
    """Exact isolation boundary for persisted and queried health evidence."""

    application_id: str = Field(
        default="agentic-application",
        min_length=1,
        max_length=128,
        pattern=r"^[A-Za-z0-9][A-Za-z0-9_.:/-]*$",
    )
    tenant_ref: str = Field(
        default="system",
        min_length=1,
        max_length=256,
        pattern=r"^[A-Za-z0-9][A-Za-z0-9_.:/-]*$",
    )
    environment: str = Field(default="dev", min_length=1, max_length=64)
    account_id: str = Field(
        default="local",
        min_length=1,
        max_length=64,
        pattern=r"^(local|[0-9]{12})$",
    )
    region: str = Field(default="local", min_length=1, max_length=64)

    @property
    def key(self) -> str:
        """Return the complete DynamoDB partition key without customer PII."""

        return "#".join(
            (
                self.application_id,
                self.tenant_ref,
                self.environment,
                self.account_id,
                self.region,
            )
        )

    def metric_dimensions(self) -> dict[str, str]:
        """Return only bounded deployment dimensions; never tenant identity."""

        return {
            "application": self.application_id,
            "environment": self.environment,
            "region": self.region,
        }


class HealthDependency(ImmutableSchema):
    component_id: str = Field(min_length=1, max_length=128)
    criticality: DependencyCriticality = DependencyCriticality.CRITICAL
    purpose: str | None = Field(default=None, max_length=256)


class ComponentRef(ImmutableSchema):
    """Stable, non-sensitive identity for one health-managed component."""

    component_id: str = Field(
        min_length=1,
        max_length=128,
        pattern=r"^[A-Za-z0-9][A-Za-z0-9_.:/-]*$",
    )
    kind: ComponentKind
    scope: HealthScope = Field(default_factory=HealthScope)
    version: str | None = Field(default=None, max_length=128)
    desired_version: str | None = Field(default=None, max_length=128)
    registry_ref: str | None = Field(default=None, max_length=512)
    runtime_ref: str | None = Field(default=None, max_length=2048)
    target_ref: str | None = Field(default=None, max_length=512)
    expected: bool = True
    dependencies: tuple[HealthDependency, ...] = ()
    bootstrap_until: datetime | None = None

    @model_validator(mode="before")
    @classmethod
    def _lift_legacy_scope_fields(cls, value: Any) -> Any:
        """Accept legacy constructor fields while keeping one canonical scope."""

        if not isinstance(value, dict) or "scope" in value:
            return value
        lifted = dict(value)
        scope_values = {
            "application_id": lifted.pop("application_id", "agentic-application"),
            "tenant_ref": lifted.pop("tenant_ref", "system"),
            "environment": lifted.pop("environment", "dev"),
            "account_id": lifted.pop("account_id", "local"),
            "region": lifted.pop("region", "local") or "local",
        }
        lifted["scope"] = scope_values
        return lifted

    @field_validator("bootstrap_until")
    @classmethod
    def _bootstrap_timezone_required(cls, value: datetime | None) -> datetime | None:
        if value is not None and value.tzinfo is None:
            raise ValueError("bootstrap_until must be timezone-aware")
        return value

    @property
    def environment(self) -> str:
        return self.scope.environment

    @property
    def region(self) -> str:
        return self.scope.region

    @property
    def account_id(self) -> str:
        return self.scope.account_id

    @property
    def tenant_ref(self) -> str:
        return self.scope.tenant_ref

    @property
    def key(self) -> str:
        return f"{self.scope.key}|{self.kind.value}:{self.component_id}"

    @property
    def logical_key(self) -> str:
        return f"{self.kind.value}:{self.component_id}"

    @property
    def storage_prefix(self) -> str:
        return f"component#{self.logical_key}#"

    def metric_dimensions(self) -> dict[str, str]:
        """Return deliberately low-cardinality CloudWatch dimensions."""

        return {
            "component_type": self.kind.value,
            **self.scope.metric_dimensions(),
        }


class HealthSignal(ImmutableSchema):
    """One time-bounded observation from a self-report, probe, or passive monitor."""

    component: ComponentRef
    facet: HealthFacet
    status: HealthStatus
    producer_kind: HealthProducerKind = HealthProducerKind.CUSTOM
    source: str = Field(min_length=1, max_length=128)
    observed_at: datetime = Field(default_factory=lambda: datetime.now(UTC))
    expires_at: datetime
    reason_code: str = Field(
        default="OK",
        min_length=1,
        max_length=128,
        pattern=r"^[A-Z0-9][A-Z0-9_.-]*$",
    )
    summary: str | None = Field(default=None, max_length=512)
    trace_ref: str | None = Field(default=None, max_length=256)
    attributes: dict[str, str | int | float | bool] = Field(default_factory=dict)

    @field_validator("attributes")
    @classmethod
    def _bounded_safe_attributes(
        cls, value: dict[str, str | int | float | bool]
    ) -> dict[str, str | int | float | bool]:
        if len(value) > 16:
            raise ValueError("health attributes are limited to 16 entries")
        forbidden = {"email", "name", "address", "phone", "token", "secret", "payload"}
        for key in value:
            normalized = key.lower().replace("-", "_")
            if any(fragment in normalized for fragment in forbidden):
                raise ValueError(f"sensitive health attribute key is forbidden: {key}")
        return value

    @field_validator("observed_at", "expires_at")
    @classmethod
    def _timezone_required(cls, value: datetime) -> datetime:
        if value.tzinfo is None:
            raise ValueError("health timestamps must be timezone-aware")
        return value

    @model_validator(mode="after")
    def _expiry_after_observation(self) -> HealthSignal:
        if self.expires_at <= self.observed_at:
            raise ValueError("expires_at must be after observed_at")
        return self

    def is_stale(self, now: datetime) -> bool:
        return self.expires_at <= now


class HealthPolicy(ImmutableSchema):
    """Portable aggregation policy; applications select their own thresholds."""

    stale_liveness_is_unhealthy: bool = True
    allow_degraded_routing: bool = True
    allow_busy_routing: bool = True
    allow_bootstrap_routing: bool = True
    critical_facets: frozenset[HealthFacet] = frozenset(
        {
            HealthFacet.LIVENESS,
            HealthFacet.READINESS,
            HealthFacet.REACHABILITY,
        }
    )
    required_facets_by_kind: dict[ComponentKind, frozenset[HealthFacet]] = Field(
        default_factory=_default_required_facets
    )

    @model_validator(mode="before")
    @classmethod
    def _merge_required_facet_overrides(cls, value: Any) -> Any:
        if not isinstance(value, dict) or "required_facets_by_kind" not in value:
            return value
        merged: dict[Any, Any] = dict(_default_required_facets())
        merged.update(dict(value["required_facets_by_kind"]))
        return {**value, "required_facets_by_kind": merged}

    @field_validator("required_facets_by_kind")
    @classmethod
    def _required_facets_are_non_empty(
        cls,
        value: dict[ComponentKind, frozenset[HealthFacet]],
    ) -> dict[ComponentKind, frozenset[HealthFacet]]:
        empty = sorted(kind.value for kind, facets in value.items() if not facets)
        if empty:
            raise ValueError("required facet sets must be non-empty for: " + ", ".join(empty))
        return value

    def required_facets_for(self, kind: ComponentKind) -> frozenset[HealthFacet]:
        """Resolve a kind-specific contract, falling back to legacy defaults."""

        return self.required_facets_by_kind.get(kind, self.critical_facets)


class RuntimePlatformMetadata(ImmutableSchema):
    """Verified AgentCore Runtime platform and compute metadata."""

    runtime_id: str = Field(min_length=1, max_length=256)
    region: str = Field(min_length=1, max_length=64)
    platform_version: RuntimePlatformVersion
    compute_type: RuntimeComputeType
    capacity_provider_ref: str | None = Field(default=None, min_length=1, max_length=2048)

    @model_validator(mode="after")
    def _instances_require_capacity_provider(self) -> RuntimePlatformMetadata:
        if self.compute_type is RuntimeComputeType.INSTANCES and self.capacity_provider_ref is None:
            raise ValueError("Runtime Instances metadata requires capacity_provider_ref")
        if (
            self.compute_type is RuntimeComputeType.MICROVM
            and self.capacity_provider_ref is not None
        ):
            raise ValueError("microVM metadata cannot include capacity_provider_ref")
        return self


class HealthSnapshot(ImmutableSchema):
    """Current aggregate health for one logical component.

    ``status`` is the complete operational view and may be degraded by
    advisory evidence. ``serving_status`` is derived only from required
    serving facets and critical dependencies. Routing and promotion decisions
    use the serving view so optional telemetry cannot make a healthy target
    appear unavailable.
    """

    component: ComponentRef
    status: HealthStatus
    serving_status: HealthStatus | None = None
    advisory_status: HealthStatus | None = None
    alive: bool | None
    ready: bool | None
    reachable: bool | None
    functional: bool | None
    observed_at: datetime
    expires_at: datetime | None = None
    facets: dict[HealthFacet, HealthStatus] = Field(default_factory=dict)
    reason_codes: tuple[str, ...] = ()
    stale_facets: tuple[HealthFacet, ...] = ()
    evidence: tuple[HealthSignal, ...] = ()
    dependency_statuses: dict[str, HealthStatus] = Field(default_factory=dict)

    @property
    def effective_serving_status(self) -> HealthStatus:
        """Return the serving view, falling back for older serialized snapshots."""

        return self.serving_status or self.status

    @property
    def routable(self) -> bool:
        return self.effective_serving_status in {
            HealthStatus.HEALTHY,
            HealthStatus.DEGRADED,
            HealthStatus.BUSY,
        }


class HealthGateDecision(ImmutableSchema):
    allowed: bool
    status: HealthStatus
    reason: str
    component: ComponentRef | None = None
    bootstrap: bool = False


class HealthPromotionDecision(ImmutableSchema):
    """Candidate-specific CD gate over exact component references."""

    allowed: bool
    reason: str
    candidate_refs: tuple[str, ...]
    blocked_refs: tuple[str, ...] = ()
    observed_at: datetime


class FleetHealthSummary(ImmutableSchema):
    generated_at: datetime
    status: HealthStatus
    serving_status: HealthStatus | None = None
    total: int
    counts: dict[HealthStatus, int]
    serving_counts: dict[HealthStatus, int] = Field(default_factory=dict)
    advisory_counts: dict[HealthStatus, int] = Field(default_factory=dict)
    alive: int
    ready: int
    routable: int
    unknown: int
    snapshots: tuple[HealthSnapshot, ...] = ()


class RuntimeHealthResponse(ImmutableSchema):
    """Side-effect-free response returned by the Runtime health contract."""

    contract: str = "agentic.health.check@v1"
    component_id: str
    component_type: ComponentKind
    status: HealthStatus
    alive: bool
    ready: bool
    version: str | None = None
    observed_at: datetime
    reason_codes: tuple[str, ...] = ()
    build: dict[str, Any] = Field(default_factory=dict)
    platform_version: RuntimePlatformVersion = RuntimePlatformVersion.V1
    compute_type: RuntimeComputeType = RuntimeComputeType.MICROVM
    capacity_provider_ref: str | None = Field(default=None, min_length=1, max_length=2048)
    native_ping_status: str = Field(
        default="Healthy",
        pattern=r"^(Healthy|HealthyBusy)$",
    )

    @model_validator(mode="after")
    def _compute_metadata_is_consistent(self) -> RuntimeHealthResponse:
        if self.compute_type is RuntimeComputeType.INSTANCES and self.capacity_provider_ref is None:
            raise ValueError("Runtime Instances response requires capacity_provider_ref")
        if (
            self.compute_type is RuntimeComputeType.MICROVM
            and self.capacity_provider_ref is not None
        ):
            raise ValueError("microVM response cannot include capacity_provider_ref")
        return self


class HealthCheckRequest(ImmutableSchema):
    """Reserved runtime payload recognized before application business dispatch."""

    version: str = Field(default="v1", pattern=r"^v1$")
    mode: str = Field(default="readiness", pattern=r"^(liveness|readiness)$")

    @classmethod
    def from_payload(cls, payload: Any) -> HealthCheckRequest | None:
        if not isinstance(payload, dict) or set(payload) != {"_agentic_health"}:
            return None
        marker = payload.get("_agentic_health")
        if not isinstance(marker, dict):
            return None
        return cls.model_validate(marker)


_PRODUCER_FACETS: dict[HealthProducerKind, frozenset[HealthFacet]] = {
    HealthProducerKind.RUNTIME_SELF: frozenset(
        {HealthFacet.LIVENESS, HealthFacet.READINESS, HealthFacet.PLATFORM}
    ),
    HealthProducerKind.EXTERNAL_PROBE: frozenset(
        {HealthFacet.REACHABILITY, HealthFacet.READINESS, HealthFacet.PLATFORM}
    ),
    HealthProducerKind.ROUTING_PASSIVE: frozenset(
        {HealthFacet.REACHABILITY, HealthFacet.RELIABILITY, HealthFacet.LATENCY}
    ),
    HealthProducerKind.DURABLE: frozenset(
        {HealthFacet.DURABILITY, HealthFacet.SATURATION, HealthFacet.READINESS}
    ),
    HealthProducerKind.EVALUATION: frozenset({HealthFacet.QUALITY}),
    HealthProducerKind.FINOPS: frozenset({HealthFacet.FINOPS}),
    HealthProducerKind.AGENTCORE_CONTROL: frozenset(
        {HealthFacet.PLATFORM, HealthFacet.READINESS, HealthFacet.REACHABILITY}
    ),
    HealthProducerKind.AWS_HEALTH: frozenset({HealthFacet.DEPENDENCIES}),
    HealthProducerKind.CLOUDTRAIL: frozenset({HealthFacet.GOVERNANCE}),
    HealthProducerKind.AWS_OBSERVABILITY: frozenset(
        {
            HealthFacet.REACHABILITY,
            HealthFacet.RELIABILITY,
            HealthFacet.LATENCY,
            HealthFacet.SATURATION,
            HealthFacet.UTILIZATION,
        }
    ),
}


def validate_producer_facet(signal: HealthSignal) -> None:
    """Reject producer/facet mismatches while leaving custom ports extensible."""

    allowed = _PRODUCER_FACETS.get(signal.producer_kind)
    if allowed is not None and signal.facet not in allowed:
        raise ValueError(f"{signal.producer_kind.value} cannot publish {signal.facet.value} health")


def producer_facet_policy() -> dict[str, tuple[str, ...]]:
    """Return the portable producer/facet policy for constrained transports."""

    return {
        producer.value: tuple(sorted(facet.value for facet in facets))
        for producer, facets in sorted(
            _PRODUCER_FACETS.items(),
            key=lambda item: item[0].value,
        )
    }
