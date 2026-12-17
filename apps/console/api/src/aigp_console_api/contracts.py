"""Stable API contracts for the AIGP Console."""

from __future__ import annotations

import hashlib
import json
from datetime import UTC, datetime
from enum import StrEnum
from typing import Annotated, Any, Literal

from pydantic import AwareDatetime, Field, model_validator

from agentic_harness.core import ControlProfileManifest
from agentic_harness.shared.contracts import ImmutableSchema
from agentic_harness_delivery.deployment import DeploymentReviewReceipt

Reference = Annotated[str, Field(min_length=1, max_length=512, pattern=r"\S")]


# The signed-in principal: actions, scopes, persona roles, visible sections and hardening profile.
class ConsoleSession(ImmutableSchema):
    subject: str
    actions: tuple[str, ...]
    scope_refs: tuple[str, ...]
    action_scope_refs: dict[str, tuple[str, ...]] | None = None
    console_roles: tuple[str, ...] = ()
    visible_sections: tuple[str, ...] = ()
    # The active hardening profile (production/hardening.toml HardeningMode), shown as the Console profile banner.
    hardening_profile: Literal["demo", "production"] = "production"


# An SDK release the Console was built against.
class PublishedSDKRelease(ImmutableSchema):
    version: str
    distributions: tuple[str, ...]
    source_revision: str
    registry: str
    signature_ref: str
    evidence_refs: tuple[str, ...]


def utc_now() -> datetime:
    """The current time in UTC."""
    return datetime.now(UTC)


# Levels of the scope hierarchy.
class ScopeType(StrEnum):
    ORGANISATION = "organisation"
    ENVIRONMENT = "environment"
    APPLICATION = "application"
    AGENT = "agent"
    TARGET = "target"


# A scope the Console knows, with its parent.
class ScopeRef(ImmutableSchema):
    scope_type: ScopeType
    safe_ref: str = Field(min_length=1, max_length=512)
    display_name: str = Field(min_length=1, max_length=256)
    parent_ref: str | None = None
    security_domain_ref: str = Field(min_length=1, max_length=512)
    environment: str | None = None


class AllocatedScopeRef(ScopeRef):
    """Composite authority scope with separate canonical workspace coordinates."""
    application_ref: str = Field(pattern=r"^application:[A-Za-z0-9_.:-]+$", max_length=512)
    environment_ref: str = Field(pattern=r"^environment:[A-Za-z0-9_.:-]+$", max_length=512)


# Lifecycle states of a Console job.
class JobState(StrEnum):
    QUEUED = "queued"
    RUNNING = "running"
    SUCCEEDED = "succeeded"
    FAILED = "failed"
    CANCELLED = "cancelled"


# A queued or running Console job and its outcome.
class ConsoleJob(ImmutableSchema):
    version: int = 0
    job_ref: str
    kind: str
    state: JobState
    requested_by_ref: str
    scope_ref: str
    journey_ref: str
    created_at: datetime
    updated_at: datetime
    progress: int = Field(default=0, ge=0, le=100)
    terminal_outcome: str | None = None
    evidence_refs: tuple[str, ...] = ()
    provider_request_ref: str | None = None


# One ordered event of a job.
class ConsoleEvent(ImmutableSchema):
    sequence: int = Field(ge=1)
    job_ref: str
    event_type: str
    observed_at: datetime
    message: str
    evidence_ref: str | None = None


# The error body the API returns.
class ConsoleError(ImmutableSchema):
    code: str
    message: str
    correlation_ref: str
    retriable: bool = False
    owning_capability: str
    location: str | None = None


# A control profile draft and its revision.
class ControlDraft(ImmutableSchema):
    draft_ref: str
    revision: int = Field(ge=1)
    manifest: ControlProfileManifest
    effective_digest: str
    state: str = "draft"
    updated_at: datetime


# One capability's simulated outcome.
class ControlSimulationFinding(ImmutableSchema):
    capability: str
    outcome: str
    reason_code: str
    evidence_ref: str | None = None


# The simulated outcome of a draft's effective profile.
class ControlSimulation(ImmutableSchema):
    draft_ref: str
    effective_digest: str
    outcome: str
    findings: tuple[ControlSimulationFinding, ...]
    observed_at: datetime


# An activated control profile version for a scope.
class ControlActivation(ImmutableSchema):
    version: int = Field(default=0, ge=0)
    profile_ref: str
    digest: str
    activated_by_ref: str
    authorization_decision_ref: str
    activated_at: datetime
    previous_profile_ref: str | None = None
    evidence_refs: tuple[str, ...] = ()


# Systems and deployments an activation would affect.
class ControlImpact(ImmutableSchema):
    draft_ref: str
    effective_digest: str
    affected_system_refs: tuple[str, ...]
    affected_candidate_refs: tuple[str, ...]
    blockers: tuple[str, ...]
    observed_at: datetime


# An audit event of a control activation or rollback.
class ControlEvent(ImmutableSchema):
    event_ref: str
    scope_ref: str
    profile_ref: str
    action: str
    actor_ref: str
    authorization_decision_ref: str
    observed_at: datetime
    evidence_refs: tuple[str, ...] = ()


# An agent of a system with its registry, prompt and model references.
class AgentBinding(ImmutableSchema):
    agent_ref: Reference
    registry_manifest_ref: Reference
    prompt_bundle_ref: Reference
    context_profile_ref: Reference
    inference_requirement_ref: Reference
    memory_profile_ref: Reference | None = None
    input_contract_ref: Reference
    output_contract_ref: Reference
    capability_refs: tuple[Reference, ...] = ()
    runtime_requirement_ref: Reference
    identity_requirement_ref: Reference


# A directed edge between agents of a system.
class SystemEdge(ImmutableSchema):
    edge_ref: Reference
    source_ref: Reference
    target_ref: Reference
    operation: Reference
    input_contract_ref: Reference
    output_contract_ref: Reference
    authorization_action: Reference
    context_fields: tuple[Reference, ...] = ()
    max_iterations: int | None = Field(default=None, ge=1, le=100)
    termination_condition_ref: Reference | None = None
    verifier_agent_ref: Reference | None = None

    @model_validator(mode="after")
    def validate_loop(self) -> SystemEdge:
        """A loop needs both max_iterations and a termination condition, or neither."""
        if (self.max_iterations is None) != (self.termination_condition_ref is None):
            raise ValueError(
                "bounded loops require both max_iterations and termination_condition_ref"
            )
        return self


# The declared agents and edges of an agentic system.
class AgenticSystemManifest(ImmutableSchema):
    schema_version: Literal["1.0"] = "1.0"
    system_ref: Reference
    version: int = Field(ge=1)
    application_ref: Reference
    environment: Reference
    control_profile_ref: Reference
    control_profile_digest: str = Field(pattern=r"^sha256:[0-9a-f]{64}$")
    agents: tuple[AgentBinding, ...]
    edges: tuple[SystemEdge, ...]
    entry_boundaries: tuple[Reference, ...]
    output_contract_refs: tuple[Reference, ...]
    evaluation_profile_refs: tuple[Reference, ...]
    runtime_requirements: tuple[Reference, ...]

    @model_validator(mode="after")
    def validate_topology(self) -> AgenticSystemManifest:
        """Refuse duplicate agents and edges that name unknown agents."""
        agent_refs = [agent.agent_ref for agent in self.agents]
        if len(agent_refs) != len(set(agent_refs)):
            raise ValueError("agent references must be unique")
        if len(self.entry_boundaries) != len(set(self.entry_boundaries)):
            raise ValueError("entry boundary references must be unique")
        if set(agent_refs) & set(self.entry_boundaries):
            raise ValueError("agent and entry boundary references must be distinct")
        if len(self.edges) != len({edge.edge_ref for edge in self.edges}):
            raise ValueError("edge references must be unique")
        known = set(agent_refs) | set(self.entry_boundaries)
        for edge in self.edges:
            if edge.source_ref not in known or edge.target_ref not in known:
                raise ValueError(f"edge {edge.edge_ref} references an unknown node")
            if edge.verifier_agent_ref is not None and edge.verifier_agent_ref not in agent_refs:
                raise ValueError(f"edge {edge.edge_ref} references an unknown verifier agent")
        return self

    @property
    def digest(self) -> str:
        """SHA-256 of the manifest's canonical JSON."""
        encoded = json.dumps(
            self.model_dump(mode="json"),
            sort_keys=True,
            separators=(",", ":"),
        ).encode()
        return f"sha256:{hashlib.sha256(encoded).hexdigest()}"


# One finding of a system validation.
class ValidationFinding(ImmutableSchema):
    severity: str
    code: str
    message: str
    location: str | None = None


# The validation result of a system manifest.
class SystemValidation(ImmutableSchema):
    system_ref: str
    digest: str
    valid: bool
    findings: tuple[ValidationFinding, ...]
    evidence_refs: tuple[str, ...]


# One CI or evaluation gate outcome; unknown stays unknown.
class CIGateOutcome(ImmutableSchema):
    check_ref: str
    kind: Literal["ci", "evaluation"]
    state: Literal["passed", "failed", "unknown"]
    evidence_refs: tuple[str, ...] = ()
    observed_at: datetime | None = None


class BuildSetupSnapshot(ImmutableSchema):
    """Immutable delivery choices bound into the candidate's signed artifact."""
    use_case: str = Field(min_length=1, max_length=512, pattern=r"\S")
    owner_ref: Reference
    runtime_ref: Reference
    sdk_ref: Reference
    orchestration_ref: Reference
    identity_ref: Reference
    budget_profile_ref: Reference | None = None
    required_gate_refs: tuple[Reference, ...]
    evaluation_profile_refs: tuple[Reference, ...]
    version: int = Field(ge=1)
    system_ref: Reference
    application_ref: Reference
    digest: str = Field(pattern=r"^sha256:[0-9a-f]{64}$")
    updated_at: AwareDatetime
    updated_by_ref: Reference


# A certified build of a system, bound to its evidence.
class ReleaseCandidate(ImmutableSchema):
    candidate_ref: str
    release_id: str
    system_ref: str
    system_digest: str
    control_profile_ref: str
    control_profile_digest: str
    source_revision: str
    signature_ref: str
    ci_profile_ref: str
    state: str
    evidence_refs: tuple[str, ...]
    created_at: datetime
    artifact_ref: str | None = None
    artifact_digest: str | None = None
    governance_digest: str | None = None
    build_setup_digest: str | None = None
    build_setup_snapshot: BuildSetupSnapshot | None = None
    owner_configuration_digest: str | None = None
    owner_configuration_snapshot: dict[str, Any] = Field(default_factory=dict)
    marketplace_lineage_snapshot: dict[str, Any] = Field(default_factory=dict)
    gate_outcomes: tuple[CIGateOutcome, ...] = ()


# A deployment target the Console can promote to.
class ConsoleDeploymentTarget(ImmutableSchema):
    target_ref: str
    display_name: str
    environment: str
    application_ref: str
    provider: str
    scope_ref: str


class DeploymentReviewProjection(ImmutableSchema):
    """Console-owned projection; Delivery retains receipt validation and execution."""

    version: int = 0
    review_ref: str
    candidate_ref: str
    target_ref: str
    environment: str
    application_ref: str
    requested_by_ref: str
    job_ref: str
    journey_ref: str
    state: str
    created_at: datetime
    updated_at: datetime
    plan_digest: str | None = None
    expires_at: datetime | None = None
    receipt: DeploymentReviewReceipt | None = None
    evidence_refs: tuple[str, ...] = ()
    failure: str | None = None
    governance_digest: str | None = None


class ConsoleApproval(ImmutableSchema):
    """Authenticated human decision, signed by a separately scoped issuer adapter."""

    approval_ref: str
    review_ref: str
    plan_digest: str
    actor_ref: str
    authorization_decision_ref: str
    authentication_request_ref: str
    approved_at: datetime
    expires_at: datetime
    issuer_ref: str
    proof: str
    separation_of_duties: str | None = None  # "off (demo)": the preparer approved (hardening.toml)


# A worker-owned state document.
class WorkerDocument(ImmutableSchema):
    document_ref: str
    attributes: dict[str, Any]
    version: int = 0  # conditional-replace revision (EXE-1 leases); 0 for write-once documents


# A candidate's promotion to an environment.
class PromotionProjection(ImmutableSchema):
    promotion_ref: str
    candidate_ref: str
    environment: str
    state: str
    states: tuple[str, ...]
    requested_by_ref: str
    journey_ref: str
    evidence_refs: tuple[str, ...]
    updated_at: datetime
    provider_request_ref: str | None = None


class IdempotencyRecord(ImmutableSchema):
    """Durable binding between one mutation key and its first result."""

    idempotency_key: str = Field(min_length=1, max_length=512)
    operation: str = Field(min_length=1, max_length=128)
    request_digest: str = Field(pattern=r"^sha256:[0-9a-f]{64}$")
    result_ref: str = Field(min_length=1, max_length=512)
    secondary_ref: str | None = Field(default=None, max_length=512)
    created_at: datetime


# Operational counts of a scope at one observation time.
class OperationalSummary(ImmutableSchema):
    scope_ref: str
    observed_at: datetime
    freshness_seconds: int = Field(ge=0)
    active_journeys: int = Field(ge=0)
    success_rate: float | None = Field(default=None, ge=0, le=1)
    error_rate: float | None = Field(default=None, ge=0, le=1)
    latency_p95_ms: float | None = Field(default=None, ge=0)
    policy_denials: int = Field(ge=0)
    guardrail_interventions: int = Field(ge=0)
    open_resilience_overrides: int = Field(ge=0)
    pending_reviews: int = Field(ge=0)
    health_status: str
    release_ref: str | None = None


# A component's observed health with its expiry.
class HealthProjection(ImmutableSchema):
    component_ref: str
    scope_ref: str
    application_ref: Reference | None = Field(default=None, description="Exact application binding for deployment health; all four deployment binding fields must be supplied together.")
    candidate_ref: Reference | None = Field(default=None, description="Certified candidate observed by this deployment health check.")
    target_ref: Reference | None = Field(default=None, description="Exact deployment target observed by this health check.")
    deployment_ref: Reference | None = Field(default=None, description="Exact verified deployment review observed by this health check. Unbound records describe scope/component health only.")
    status: str
    facets: dict[str, str]
    dependencies: tuple[str, ...] = ()
    reason_codes: tuple[str, ...] = ()
    observed_at: AwareDatetime
    expires_at: AwareDatetime

    @model_validator(mode="after")
    def advancing_expiry(self):
        """Expiry must follow observation, and deployment bindings come all together."""
        if self.expires_at <= self.observed_at:
            raise ValueError("Health observation expiry must advance beyond observation time")
        bindings = (self.application_ref, self.candidate_ref, self.target_ref, self.deployment_ref)
        if any(value is not None for value in bindings) and any(value is None for value in bindings):
            raise ValueError("Deployment health requires application, candidate, target and deployment bindings together")
        return self


# A human review task as the queue shows it.
class ReviewProjection(ImmutableSchema):
    review_ref: str
    scope_ref: str
    state: str
    task_type: str
    created_at: AwareDatetime
    expires_at: AwareDatetime | None = None
    assigned_to_ref: str | None = None
    payload_ref: str | None = None


# One evidence record of a journey.
class EvidenceProjection(ImmutableSchema):
    evidence_ref: str
    journey_ref: str
    category: str
    outcome: str
    producer: str
    observed_at: datetime
    attributes: dict[str, Any] = Field(default_factory=dict)


__all__ = [
    "AgentBinding",
    "AgenticSystemManifest",
    "ConsoleError",
    "ConsoleEvent",
    "ConsoleJob",
    "ControlActivation",
    "ControlDraft",
    "ControlEvent",
    "ControlImpact",
    "ControlSimulation",
    "ControlSimulationFinding",
    "EvidenceProjection",
    "HealthProjection",
    "IdempotencyRecord",
    "JobState",
    "OperationalSummary",
    "PromotionProjection",
    "ReleaseCandidate",
    "ReviewProjection",
    "ScopeRef",
    "ScopeType",
    "SystemEdge",
    "SystemValidation",
    "ValidationFinding",
    "utc_now",
]
