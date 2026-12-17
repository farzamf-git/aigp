"""Closed, redacted Temporal operations contracts owned by the Console.

Provider names and native identifiers are projections of trusted bindings. They
are never credentials or permission to inspect a supplied native execution.
"""
from __future__ import annotations

from datetime import UTC, datetime, timedelta
from enum import Enum
from typing import Annotated, Literal

from pydantic import (
    AwareDatetime,
    ConfigDict,
    Field,
    StrictBool,
    StrictFloat,
    StrictInt,
    field_validator,
    model_validator,
)

from agentic_harness.shared.contracts import ImmutableSchema

Ref = Annotated[str, Field(min_length=1, max_length=256, pattern=r"^[^\x00-\x1f\x7f]+$")]
Digest = Annotated[str, Field(pattern=r"^sha256:[0-9a-f]{64}$")]
SafeCode = Annotated[str, Field(min_length=1, max_length=128, pattern=r"^[A-Za-z0-9_.:-]+$")]
NonnegativeInt = Annotated[StrictInt, Field(ge=0)]
PositiveInt = Annotated[StrictInt, Field(ge=1)]
FiniteNumber = Annotated[StrictFloat | StrictInt, Field(allow_inf_nan=False)]
NonnegativeNumber = Annotated[FiniteNumber, Field(ge=0)]
TaskType = Literal["workflow", "activity"]
Coverage = Literal["complete", "partial", "retention_expired", "unavailable"]
NativeWorkflowStatus = Literal["running", "completed", "failed", "cancelled", "terminated", "continued_as_new", "timed_out"]
CapabilityKey = Literal["exact_run_describe", "history", "safe_metadata_query", "enhanced_queue_stats", "worker_deployments", "sdk_metrics", "native_ui_link"]
MetricKey = Literal["backlog_count", "oldest_age_seconds", "arrival_per_second", "dispatch_per_second", "schedule_to_start_seconds", "slots_available", "slots_used", "workflow_count", "activity_execution_seconds"]
ReviewState = Literal["OPEN", "CLAIMED", "APPROVED", "DENIED", "MORE_INFO_REQUIRED", "EXPIRED", "CANCELLED"]
ReleaseIntentState = Literal["PENDING", "DISPATCHING", "SUBMITTED", "COMPLETED", "SUPERSEDED", "ABANDONED"]


class TemporalModel(ImmutableSchema):
    model_config = ConfigDict(extra="forbid", frozen=True, validate_default=True)

    @field_validator("*", mode="after")
    @classmethod
    def utc_dates(cls, value):
        if isinstance(value, datetime):
            return value.astimezone(UTC)
        return value


class Availability(str, Enum):
    AVAILABLE = "available"
    STALE = "stale"
    NOT_CONNECTED = "not_connected"
    UNSUPPORTED = "unsupported"
    NOT_RECORDED = "not_recorded"
    ACCESS_DENIED = "access_denied"
    UNAVAILABLE = "unavailable"


class Observation(TemporalModel):
    source_ref: Ref
    observed_at: AwareDatetime | None = None
    expires_at: AwareDatetime | None = None
    availability: Availability
    reason_code: SafeCode | None = None
    verification_ref: Ref | None = None

    @model_validator(mode="after")
    def advancing(self):
        if self.availability in {Availability.AVAILABLE, Availability.STALE}:
            if self.observed_at is None or self.expires_at is None or self.expires_at <= self.observed_at:
                raise ValueError("observed values require advancing acquisition/expiry times")
        if self.availability is not Availability.AVAILABLE and self.reason_code is None:
            raise ValueError("non-available observations require a safe reason")
        return self

    def current(self, now: datetime) -> Observation:
        if self.availability is Availability.AVAILABLE and self.observed_at > now + timedelta(seconds=5):
            return self.model_copy(update={"availability": Availability.STALE, "reason_code": "SOURCE_CLOCK_INVALID"})
        if self.availability is Availability.AVAILABLE and self.expires_at <= now:
            return self.model_copy(update={"availability": Availability.STALE, "reason_code": "OBSERVATION_EXPIRED"})
        return self


class Observed[T](TemporalModel):
    value: T | None = None
    observation: Observation

    @model_validator(mode="after")
    def truthful(self):
        if self.observation.availability is Availability.AVAILABLE and self.value is None:
            raise ValueError("available observation requires a value")
        if self.observation.availability not in {Availability.AVAILABLE, Availability.STALE} and self.value is not None:
            raise ValueError("unavailable observations cannot invent a value")
        return self


class ScopeModel(TemporalModel):
    platform_application_ref: Ref
    environment: Ref


class ReleaseIdentity(TemporalModel):
    release_ref: Ref | None = None
    candidate_ref: Ref | None = None
    source_revision: str | None = Field(default=None, max_length=128)
    sdk_release_ref: Ref | None = None
    worker_deployment_ref: Ref | None = None
    build_id: Ref | None = None
    image_digest: Digest | None = None
    configuration_digest: Digest | None = None
    verification_refs: tuple[Ref, ...] = Field(default=(), max_length=64)


class TemporalServiceBinding(ScopeModel):
    schema_id: Literal["aigp.temporal.service-binding@v1"] = "aigp.temporal.service-binding@v1"
    service_binding_ref: Ref
    owner_ref: Ref
    ownership: Literal["shared", "application"]
    provider_profile_ref: Ref
    connection_profile_ref: Ref
    revision: PositiveInt
    effective_snapshot_ref: Ref
    effective_snapshot_digest: Digest
    namespace_binding_refs: tuple[Ref, ...] = Field(default=(), max_length=64)
    capability_observation_ref: Ref
    metrics_binding_ref: Ref | None = None
    ui_binding_ref: Ref | None = None


class TemporalNamespaceBinding(ScopeModel):
    schema_id: Literal["aigp.temporal.namespace-binding@v1"] = "aigp.temporal.namespace-binding@v1"
    namespace_binding_ref: Ref
    service_binding_ref: Ref
    namespace_name: Ref
    authorization_profile_ref: Ref
    starter_identity_ref: Ref
    worker_identity_refs: tuple[Ref, ...] = Field(max_length=64)
    queue_binding_refs: tuple[Ref, ...] = Field(max_length=64)
    retention_policy_ref: Ref
    codec_policy_ref: Ref
    aggregate_scope: Literal["isolated_namespace", "ownership_ledger", "platform_only"]
    revision: PositiveInt
    verification_refs: tuple[Ref, ...] = Field(default=(), max_length=64)


class TemporalQueueBinding(ScopeModel):
    schema_id: Literal["aigp.temporal.queue-binding@v1"] = "aigp.temporal.queue-binding@v1"
    queue_binding_ref: Ref
    namespace_binding_ref: Ref
    service_binding_ref: Ref
    queue_name: Ref
    task_types: tuple[TaskType, ...] = Field(min_length=1, max_length=2)
    workflow_types: tuple[Ref, ...] = Field(default=(), max_length=64)
    activity_types: tuple[Ref, ...] = Field(default=(), max_length=64)
    deployment_refs: tuple[Ref, ...] = Field(default=(), max_length=64)
    compute_target_refs: tuple[Ref, ...] = Field(default=(), max_length=64)
    metric_mapping_refs: tuple[Ref, ...] = Field(default=(), max_length=64)
    aggregate_scope: Literal["application_exclusive", "shared"] = "shared"

    @model_validator(mode="after")
    def unique_types(self):
        if len(set(self.task_types)) != len(self.task_types):
            raise ValueError("task types must be unique")
        return self


class TemporalCapabilityView(TemporalModel):
    capability_key: CapabilityKey
    state: Literal["supported", "unsupported", "unverified"]
    provider_version_ref: Ref | None = None
    sdk_version_ref: Ref | None = None
    observation: Observation


class TemporalNamespaceView(ScopeModel):
    schema_id: Literal["aigp.temporal.namespace-view@v1"] = "aigp.temporal.namespace-view@v1"
    namespace_binding_ref: Ref
    service_binding_ref: Ref
    namespace_name: Ref
    aggregate_scope: Literal["isolated_namespace", "ownership_ledger", "platform_only"]
    queue_binding_refs: tuple[Ref, ...] = Field(max_length=64)
    capabilities: tuple[TemporalCapabilityView, ...] = Field(default=(), max_length=7)
    observation: Observation


class TemporalVersions(TemporalModel):
    server: Ref | None = None
    sdk: Ref | None = None
    ui: Ref | None = None


class TemporalServiceView(ScopeModel):
    schema_id: Literal["aigp.temporal.service-view@v1"] = "aigp.temporal.service-view@v1"
    service_binding_ref: Ref
    owner_ref: Ref
    ownership: Literal["shared", "application"]
    provider_label: Ref
    location_label: Ref | None = None
    desired_versions: TemporalVersions
    observed_versions: Observed[TemporalVersions]
    connection: Observed[Literal["reachable", "unreachable"]]
    capabilities: tuple[TemporalCapabilityView, ...] = Field(default=(), max_length=7)
    namespaces: tuple[TemporalNamespaceView, ...] = Field(default=(), max_length=64)


class TemporalPollerView(TemporalModel):
    poller_ref: Ref
    task_type: TaskType
    queue_binding_ref: Ref
    last_access_at: AwareDatetime | None = None
    observed_version: ReleaseIdentity | None = None
    compute_binding_ref: Ref | None = None
    join_state: Literal["verified", "unjoined"]
    observation: Observation

    @model_validator(mode="after")
    def verified_join(self):
        if self.join_state == "verified" and (
            self.compute_binding_ref is None or self.observed_version is None
            or not self.observed_version.verification_refs
            or self.observation.verification_ref is None
        ):
            raise ValueError("verified poller requires independent compute/version join evidence")
        return self


class TemporalQueueView(ScopeModel):
    schema_id: Literal["aigp.temporal.queue-view@v1"] = "aigp.temporal.queue-view@v1"
    queue_binding_ref: Ref
    namespace_binding_ref: Ref
    queue_name: Ref
    task_type: TaskType
    deployment_version_refs: tuple[Ref, ...] = Field(default=(), max_length=64)
    backlog_count: Observed[NonnegativeInt]
    oldest_age_seconds: Observed[NonnegativeNumber]
    arrival_per_second: Observed[NonnegativeNumber]
    dispatch_per_second: Observed[NonnegativeNumber]
    growth_per_second: Observed[FiniteNumber]
    rate_window_seconds: PositiveInt | None = None
    pollers: tuple[TemporalPollerView, ...] = Field(default=(), max_length=100)
    coverage: Coverage
    exclusion_reason_codes: tuple[SafeCode, ...] = Field(default=(), max_length=32)


class TemporalWorkerView(ScopeModel):
    schema_id: Literal["aigp.temporal.worker-view@v1"] = "aigp.temporal.worker-view@v1"
    worker_version_ref: Ref
    namespace_binding_ref: Ref
    compute_binding_ref: Ref
    intended: ReleaseIdentity
    observed: Observed[ReleaseIdentity]
    routing: Observed[Literal["current", "ramping", "pinned", "draining", "drained", "retained", "unverified"]]
    native_routing_status: Ref | None = None
    task_state: Observed[Literal["running", "pending", "stopped", "unverified"]]
    self_ready: Observed[StrictBool]
    self_draining: Observed[StrictBool]
    usable: Observed[StrictBool]
    poller_refs: tuple[Ref, ...] = Field(default=(), max_length=100)
    verification_refs: tuple[Ref, ...] = Field(default=(), max_length=64)

    @model_validator(mode="after")
    def usable_proof(self):
        if self.usable.value is True and self.usable.observation.availability is Availability.AVAILABLE:
            facts = (self.observed, self.task_state, self.self_ready, self.self_draining)
            if any(fact.observation.availability is not Availability.AVAILABLE for fact in facts):
                raise ValueError("usable worker requires independent available dependencies")
            version = self.observed.value
            if (self.task_state.value != "running" or self.self_ready.value is not True
                    or self.self_draining.value is not False or not self.poller_refs
                    or not self.verification_refs or version is None
                    or not version.verification_refs):
                raise ValueError("usable worker requires compute, readiness, pollers and verification")
            fields = ("build_id", "image_digest", "configuration_digest")
            if any(getattr(version, name) is None or getattr(version, name) != getattr(self.intended, name) for name in fields):
                raise ValueError("usable observed release must match the intended immutable version")
        return self


class AllowedReviewAction(TemporalModel):
    action: Literal["claim", "release", "APPROVED", "DENIED", "MORE_INFO_REQUIRED"]
    allowed: StrictBool
    required_review_version: NonnegativeInt
    required_case_version: NonnegativeInt
    reason_code: SafeCode | None = None
    observation: Observation


class TemporalHumanWorkView(ScopeModel):
    schema_id: Literal["aigp.temporal.human-work-view@v1"] = "aigp.temporal.human-work-view@v1"
    review_ref: Ref
    review_version: NonnegativeInt
    execution_binding_ref: Ref
    decision: Observed[ReviewState]
    delivery: Observed[ReleaseIntentState]
    workflow: Observed[NativeWorkflowStatus]
    business: Observed[SafeCode]
    repair_required: Observed[StrictBool] | None = None
    delivery_age_seconds: NonnegativeNumber | None = None
    deadline_at: AwareDatetime | None = None
    terminal_artifact_verification_ref: Ref | None = None
    update_delivery_ref: Ref | None = None
    allowed_actions: tuple[AllowedReviewAction, ...] = Field(default=(), max_length=5)

    @model_validator(mode="after")
    def repair_is_separate(self):
        if (self.repair_required is not None and self.repair_required.value is True) or self.workflow.value in {"completed", "failed", "cancelled", "terminated", "continued_as_new", "timed_out"}:
            if any(x.allowed and x.action in {"APPROVED", "DENIED"} for x in self.allowed_actions):
                raise ValueError("terminal/dead-letter execution requires operational repair")
        return self


class DomainCase(TemporalModel):
    case_record_ref: Ref
    journey_ref: Ref


class TemporalWorkflowView(ScopeModel):
    schema_id: Literal["aigp.temporal.workflow-view@v1"] = "aigp.temporal.workflow-view@v1"
    execution_binding_ref: Ref
    service_binding_ref: Ref
    namespace_binding_ref: Ref
    workflow_id: Ref
    run_id: Ref
    workflow_type: Ref
    native_status: Observed[NativeWorkflowStatus]
    domain_state: Observed[SafeCode]
    started_at: AwareDatetime | None = None
    closed_at: AwareDatetime | None = None
    snapshot_ref: Ref
    snapshot_digest: Digest
    release: ReleaseIdentity
    observed_activity_version_refs: tuple[Ref, ...] = Field(default=(), max_length=64)
    downstream_binding_refs: tuple[Ref, ...] = Field(default=(), max_length=64)
    human_work: TemporalHumanWorkView | None = None
    domain_case: DomainCase | None = None
    verification_refs: tuple[Ref, ...] = Field(default=(), max_length=64)


class TemporalMetadataView(ScopeModel):
    schema_id: Literal["aigp.temporal.metadata-view@v1"] = "aigp.temporal.metadata-view@v1"
    execution_binding_ref: Ref
    domain_state: Observed[SafeCode]


class TemporalHistoryEvent(TemporalModel):
    execution_binding_ref: Ref
    event_id: PositiveInt
    event_type: SafeCode
    event_time: AwareDatetime
    phase_ref: Ref | None = None
    activity_type: Ref | None = None
    attempt: PositiveInt | None = None
    update_ref: Ref | None = None
    safe_outcome_code: SafeCode | None = None
    evidence_refs: tuple[Ref, ...] = Field(default=(), max_length=64)
    redacted: Literal[True] = True


class TemporalHistoryPage(ScopeModel):
    schema_id: Literal["aigp.temporal.history-page@v1"] = "aigp.temporal.history-page@v1"
    execution_binding_ref: Ref
    items: tuple[TemporalHistoryEvent, ...] = Field(max_length=100)
    next_cursor: str | None = Field(default=None, max_length=256)
    has_more: StrictBool
    high_water_event_id: NonnegativeInt | None = None
    coverage: Coverage
    observation: Observation
    omission_reason_code: SafeCode | None = None

    @model_validator(mode="after")
    def page_identity(self):
        if self.has_more != bool(self.next_cursor):
            raise ValueError("has_more must match authorized next cursor")
        if any(x.execution_binding_ref != self.execution_binding_ref for x in self.items):
            raise ValueError("history records must belong to the exact execution")
        ids = [x.event_id for x in self.items]
        if ids != sorted(set(ids)):
            raise ValueError("history event IDs must be unique and increasing")
        return self


class TemporalMetricPoint(TemporalModel):
    timestamp: AwareDatetime
    value: FiniteNumber | None = None


class TemporalMetricSeries(ScopeModel):
    schema_id: Literal["aigp.temporal.metric-series@v1"] = "aigp.temporal.metric-series@v1"
    binding_ref: Ref
    metric_key: MetricKey
    source_schema_ref: Ref
    unit: Literal["count", "seconds", "per_second", "ratio"]
    labels: dict[Literal["application", "environment", "namespace_binding", "queue_binding", "worker_type", "deployment_version"], Ref]
    window_start: AwareDatetime
    window_end: AwareDatetime
    interval_seconds: PositiveInt
    points: tuple[TemporalMetricPoint, ...] = Field(max_length=300)
    sample_count: NonnegativeInt | None
    coverage: Literal["complete", "partial"] = "complete"
    aggregation: Literal["gauge", "sum", "rate", "mean", "p50", "p95", "p99"]
    observation: Observation

    @model_validator(mode="after")
    def window(self):
        if self.window_end <= self.window_start:
            raise ValueError("metric window must advance")
        if any(not self.window_start <= point.timestamp <= self.window_end for point in self.points):
            raise ValueError("metric point outside approved window")
        return self


class TemporalAggregateView(ScopeModel):
    schema_id: Literal["aigp.temporal.aggregate-view@v1"] = "aigp.temporal.aggregate-view@v1"
    namespace_binding_ref: Ref
    method: Literal["isolated_namespace", "authoritative_ownership_projection"]
    counts: dict[NativeWorkflowStatus, NonnegativeInt] | None = None
    window_start: AwareDatetime | None = None
    window_end: AwareDatetime | None = None
    coverage: Coverage
    observation: Observation

    @model_validator(mode="after")
    def no_partial_total(self):
        if self.coverage != "complete" and self.counts is not None:
            raise ValueError("partial/unavailable aggregate cannot claim complete counts")
        return self


class TemporalLinkView(TemporalModel):
    kind: Literal["observability", "native_temporal_ui"]
    url: str | None = Field(default=None, max_length=4096)
    availability: Literal["available", "unsupported", "access_denied", "not_connected"]
    resource_ref: Ref | None = None
    execution_binding_ref: Ref
    reason_code: SafeCode | None = None
    observation: Observation

    @model_validator(mode="after")
    def trusted_origin(self):
        if self.availability == "available":
            if not self.url or not (self.url.startswith("/observability?") or self.url.startswith("https://")):
                raise ValueError("available links require approved HTTPS or Console path")
            from urllib.parse import urlsplit
            parts = urlsplit(self.url)
            if parts.username or parts.password or self.url.startswith("//"):
                raise ValueError("credentials and protocol-relative URLs are forbidden")
        elif self.url is not None:
            raise ValueError("unavailable links cannot expose a URL")
        return self


class CurrentRouting(TemporalModel):
    mode: Literal["current"]
    build_id: Ref


class RampingRouting(TemporalModel):
    mode: Literal["ramping"]
    build_id: Ref
    percentage: Annotated[FiniteNumber, Field(ge=0, le=100)]


class RoutingPlanPayload(TemporalModel):
    namespace_binding_ref: Ref
    worker_deployment_ref: Ref
    candidate_ref: Ref
    routing: Annotated[CurrentRouting | RampingRouting, Field(discriminator="mode")]
    retained_version_refs: tuple[Ref, ...] = Field(default=(), max_length=32)
    reason_code: Literal["CANARY_CERTIFIED_RELEASE", "RETURN_VERIFIED_VERSION"]

    @model_validator(mode="after")
    def unique_retained(self):
        if len(set(self.retained_version_refs)) != len(self.retained_version_refs):
            raise ValueError("retained worker versions must be unique")
        return self


class RoutingPlanCommand(TemporalModel):
    schema_version: Literal["aigp.onboarding.v1"]
    subject_ref: Ref
    expected_revision: NonnegativeInt
    payload: RoutingPlanPayload


class TemporalWorkflowPage(ScopeModel):
    schema_id: Literal["aigp.temporal.workflow-page@v1"] = "aigp.temporal.workflow-page@v1"
    items: tuple[TemporalWorkflowView, ...] = Field(max_length=100)
    next_cursor: str | None = None
    has_more: StrictBool
    observed_at: AwareDatetime
    coverage: Coverage
