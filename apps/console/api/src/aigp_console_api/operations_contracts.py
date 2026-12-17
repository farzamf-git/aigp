"""Console-owned, provider-neutral operations and reviewed configuration contracts."""
from __future__ import annotations

from datetime import datetime
from typing import Literal

from pydantic import AwareDatetime, Field, model_validator

from agentic_harness.shared.contracts import ImmutableSchema
from aigp_console_api.contracts import (
    BuildSetupSnapshot,
    ConsoleEvent,
    ControlEvent,
    EvidenceProjection,
    HealthProjection,
    Reference,
    ReviewProjection,
)
from aigp_console_api.control_configuration_contracts import ControlConfigurationRecord
from aigp_console_api.enterprise_contracts import EnterpriseGovernance, FleetDeployment


class CostObservation(ImmutableSchema):
    amount: float = Field(ge=0, allow_inf_nan=False)
    currency: str = Field(min_length=3, max_length=3)
    window_start: AwareDatetime
    window_end: AwareDatetime
    source: Reference
    observed_at: AwareDatetime
    expires_at: AwareDatetime

    @model_validator(mode="after")
    def valid_window(self):
        if self.window_end <= self.window_start or self.window_end > self.observed_at or self.expires_at <= self.observed_at:
            raise ValueError("Cost windows and observation expiry must advance")
        return self


class AssetOwnership(ImmutableSchema):
    """Attributed inventory metadata. Tags never grant access or prove health."""
    project: str = Field(min_length=1, max_length=128)
    layer: Literal["platform", "application", "shared"]
    purpose: Literal["operational", "reference", "validation"]
    source_ref: Reference
    tags: dict[str, str] = Field(default_factory=dict, max_length=50)

    @model_validator(mode="after")
    def safe_metadata(self):
        if any(not key or len(key) > 128 or len(value) > 256
               or any(ord(char) < 32 or ord(char) == 127 for char in key + value)
               for key, value in self.tags.items()):
            raise ValueError("Asset tags must be bounded printable metadata")
        return self


class InventorySnapshot(ImmutableSchema):
    """Provider configuration evidence, separate from an application heartbeat."""
    source_ref: Reference
    observed_at: AwareDatetime
    expires_at: AwareDatetime
    infrastructure_status: Literal["ready", "not-ready"]
    resource_type: str = Field(min_length=1, max_length=128)

    @model_validator(mode="after")
    def bounded_observation(self):
        if self.expires_at <= self.observed_at:
            raise ValueError("Inventory snapshot validity must advance")
        return self


class ResourceInstance(ImmutableSchema):
    resource_ref: Reference
    capability: str = Field(min_length=1, max_length=128)
    group_id: Literal["core", "shared", "governance", "control_plane", "execution", "delivery"]
    label: str = Field(min_length=1, max_length=256)
    application_ref: Reference
    environment: Reference | None = None
    instance_kind: Literal["configured-binding", "registered-resource", "deployment"]
    status: str
    status_source: str
    version: str | None = None
    owner_ref: Reference | None = None
    ownership: AssetOwnership | None = None
    inventory: InventorySnapshot | None = None
    use_case: str | None = Field(default=None, max_length=512)
    provider: str | None = None
    location_ref: Reference | None = None
    deployment_ref: Reference | None = None
    system_ref: Reference | None = None
    delivery_setup_snapshot: BuildSetupSnapshot | None = None
    observed_at: AwareDatetime | None = None
    expires_at: AwareDatetime | None = None
    cost: CostObservation | None = None
    model_refs: tuple[Reference, ...] = ()
    runtime_refs: tuple[Reference, ...] = ()
    lineage_refs: tuple[Reference, ...] = ()
    configuration: dict[str, object] = Field(default_factory=dict)
    configuration_digest: str | None = None

    @model_validator(mode="after")
    def advancing_observation(self):
        if self.observed_at is not None and self.expires_at is not None and self.expires_at <= self.observed_at:
            raise ValueError("Resource observation expiry must advance beyond observation time")
        return self


class OperationGroup(ImmutableSchema):
    group_id: str
    label: str
    capabilities: tuple[str, ...]
    instances: tuple[ResourceInstance, ...]


class OperationsDashboard(ImmutableSchema):
    observed_at: datetime
    groups: tuple[OperationGroup, ...]
    fleet: tuple[FleetDeployment, ...]
    health: tuple[HealthProjection, ...]
    cost_status: Literal["observed", "stale", "unavailable"]
    model_status: Literal["configured", "unavailable"]
    pending_reviews: int = Field(ge=0)


class TraceSpan(ImmutableSchema):
    trace_ref: Reference
    span_ref: Reference
    parent_span_ref: Reference | None = None
    resource_ref: Reference
    application_ref: Reference
    environment: Reference | None = None
    operation: str = Field(min_length=1, max_length=256)
    started_at: AwareDatetime
    ended_at: AwareDatetime | None = None
    status: Literal["ok", "error", "running", "unknown"]
    source: Reference
    evidence_refs: tuple[Reference, ...] = ()

    @model_validator(mode="after")
    def monotonic_span(self):
        if self.ended_at is not None and self.ended_at < self.started_at:
            raise ValueError("Span end must not precede its start")
        return self


class ResourceLog(ImmutableSchema):
    log_ref: Reference
    resource_ref: Reference
    application_ref: Reference
    environment: Reference | None = None
    observed_at: AwareDatetime
    severity: Literal["debug", "info", "warning", "error"]
    message: str = Field(min_length=1, max_length=2000)
    source: Reference
    redacted: Literal[True]
    evidence_refs: tuple[Reference, ...] = ()


class ResourceTelemetry(ImmutableSchema):
    resource_ref: Reference
    application_ref: Reference
    environment: Reference | None = None
    source: Reference
    observed_at: AwareDatetime
    spans: tuple[TraceSpan, ...] = Field(default=(), max_length=100)
    logs: tuple[ResourceLog, ...] = Field(default=(), max_length=100)
    trace_status: Literal["available", "unavailable"] = "unavailable"
    log_status: Literal["available", "unavailable"] = "unavailable"
    reason: str = Field(max_length=512)


class ResourceDetail(ImmutableSchema):
    instance: ResourceInstance
    events: tuple[ConsoleEvent, ...] = ()
    control_events: tuple[ControlEvent, ...] = ()
    evidence: tuple[EvidenceProjection, ...] = ()
    spans: tuple[TraceSpan, ...] = ()
    logs: tuple[ResourceLog, ...] = ()
    telemetry_source: str | None = None
    telemetry_resource_ref: Reference | None = None
    telemetry_observed_at: AwareDatetime | None = None
    trace_status: Literal["available", "unavailable"] = "unavailable"
    log_status: Literal["available", "unavailable"] = "unavailable"
    telemetry_reason: str = "Native trace and log adapters are not configured; persisted Console events and evidence are shown."


class HumanReviewItem(ImmutableSchema):
    review: ReviewProjection
    digest: str
    expired: bool
    escalation: bool
    can_decide: bool
    resolution_status: Literal["available", "unavailable"]
    lineage_refs: tuple[str, ...]


class HumanDecisionRequest(ImmutableSchema):
    expected_digest: str = Field(pattern=r"^sha256:[0-9a-f]{64}$")
    decision: Literal["approve", "reject", "escalate"]
    reason: str = Field(min_length=1, max_length=1000, pattern=r"\S")


class HumanDecisionResult(ImmutableSchema):
    decision_ref: str
    review_ref: str
    decision: str
    reason: str
    state: Literal["resolved", "escalated"]
    actor_ref: str
    authorization_decision_ref: str
    observed_at: datetime
    lineage_refs: tuple[str, ...]


class RetireNominationRequest(ImmutableSchema):
    expected_nominated_at: datetime
    expected_governance_digest: str = Field(pattern=r"^sha256:[0-9a-f]{64}$")
    reason: str = Field(min_length=1, max_length=1000, pattern=r"\S")


class BuildChoices(ImmutableSchema):
    runtime_refs: tuple[Reference, ...] = ()
    sdk_refs: tuple[Reference, ...] = ()
    orchestration_refs: tuple[Reference, ...] = ()
    identity_refs: tuple[Reference, ...] = ()
    budget_profile_refs: tuple[Reference, ...] = ()
    gate_refs: tuple[Reference, ...] = ()
    evaluation_profile_refs: tuple[Reference, ...] = ()


class BuildSetupValues(ImmutableSchema):
    use_case: str = Field(min_length=1, max_length=512, pattern=r"\S")
    owner_ref: Reference
    runtime_ref: Reference
    sdk_ref: Reference
    orchestration_ref: Reference
    identity_ref: Reference
    budget_profile_ref: Reference | None = None
    required_gate_refs: tuple[Reference, ...]
    evaluation_profile_refs: tuple[Reference, ...]

    @model_validator(mode="after")
    def unique_selections(self):
        for field in ("required_gate_refs", "evaluation_profile_refs"):
            values = getattr(self, field)
            if len(values) != len(set(values)):
                raise ValueError("Required gates and evaluation selections must be unique")
        return self


class BuildSetupUpdate(BuildSetupValues):
    expected_version: int = Field(ge=0)


class BuildSetup(BuildSetupValues):
    version: int = Field(ge=1)
    system_ref: Reference
    application_ref: Reference
    digest: str
    updated_at: datetime
    updated_by_ref: str


class BuildSetupProjection(ImmutableSchema):
    setup: BuildSetup | None
    selected_system_digest: str
    choices: BuildChoices
    inherited_controls: EnterpriseGovernance
    mandatory_gate_refs: tuple[Reference, ...]
    mandatory_evaluation_profile_refs: tuple[Reference, ...]
    configuration_status: Literal["registered", "not-configured"]
    owner_configuration_digest: str | None = None
    reviewed_owner_configurations: dict[str, ControlConfigurationRecord] = Field(default_factory=dict)
    inherited_gateway_refs: tuple[Reference, ...] = ()


class AssistantRequest(ImmutableSchema):
    section: Literal["welcome", "dashboard", "health", "finops", "models", "traces", "hitl", "releases", "control", "build", "execute", "onboarding", "temporal"]
    application_ref: Reference
    environment: Reference | None = None
    system_ref: Reference | None = None
    control_mode: Literal["enterprise", "application"] = "application"
    control_capability: str | None = Field(default=None, min_length=1, max_length=128)
    message: str = Field(min_length=1, max_length=4000, pattern=r"\S")


class AssistantProposal(ImmutableSchema):
    proposal_ref: str
    section: str
    application_ref: str
    system_ref: str | None = None
    system_digest: str | None = None
    build_setup_digest: str | None = None
    governance_digest: str | None = None
    control_mode: Literal["enterprise", "application"] = "application"
    control_capability: str | None = None
    source: Literal["bedrock", "guided"]
    model_ref: str | None = None
    summary: str
    recommendations: tuple[str, ...]
    proposed_configuration: dict[str, object]
    answer: str | None = None
    cited_docs: tuple[str, ...] = ()
    configuration_format: Literal["json"] = "json"
    applies_automatically: Literal[False] = False
    can_apply: bool
    required_action: str | None = None
    context_digest: str
    observed_at: datetime
    limitation: str | None = None
