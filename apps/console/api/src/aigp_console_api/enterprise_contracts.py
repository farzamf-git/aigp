"""Console-owned enterprise governance and evidence projections."""
from __future__ import annotations

from datetime import datetime
from typing import Any, Literal

from pydantic import AwareDatetime, Field, model_validator

from agentic_harness.shared.contracts import ImmutableSchema
from aigp_console_api.contracts import AgenticSystemManifest, BuildSetupSnapshot, Reference


class EnterpriseControls(ImmutableSchema):
    identity_profile_ref: Reference | None = None
    policy_profile_refs: tuple[Reference, ...] = ()
    contract_profile_refs: tuple[Reference, ...] = ()
    guardrail_profile_refs: tuple[Reference, ...] = ()
    context_profile_ref: Reference | None = None
    rate_limit_profile_refs: tuple[Reference, ...] = ()
    finops_profile_ref: Reference | None = None
    hitl_profile_ref: Reference | None = None
    observability_profile_ref: Reference | None = None
    health_profile_ref: Reference | None = None
    ci_profile_ref: Reference | None = None
    cd_profile_ref: Reference | None = None
    deployment_profile_ref: Reference | None = None
    evaluation_profile_refs: tuple[Reference, ...] = ()
    mode: Literal["log_only", "canary", "enforce"] = "enforce"


class EnterpriseGovernance(ImmutableSchema):
    application_ref: Reference
    version: int = Field(ge=0)
    controls: EnterpriseControls
    digest: str
    configuration_digest: str | None = None
    active_control_profile_ref: str | None = None
    active_control_profile_digest: str | None = None
    updated_at: datetime
    updated_by_ref: str
    enforcement: Literal["binding-and-deployment-gates"] = "binding-and-deployment-gates"


class GovernanceUpdate(ImmutableSchema):
    application_ref: Reference
    expected_version: int = Field(ge=0)
    controls: EnterpriseControls


class NominationRequest(ImmutableSchema):
    candidate_ref: Reference
    target_ref: Reference


class CandidateNomination(ImmutableSchema):
    nomination_ref: Reference
    candidate_ref: Reference
    target_ref: Reference
    application_ref: Reference
    environment: Reference
    nominated_by_ref: Reference
    nominated_at: datetime
    governance_digest: str
    state: Literal["nominated", "retired"] = "nominated"
    version: int = Field(default=0, ge=0)
    retired_by_ref: str | None = None
    retired_at: datetime | None = None
    retirement_reason: str | None = None


class FleetDeployment(ImmutableSchema):
    deployment_ref: str
    review_ref: str
    candidate_ref: str
    release_id: str
    system_ref: str
    application_ref: str
    environment: str
    target_ref: str
    provider: str
    agent_refs: tuple[str, ...]
    source_revision: str
    system_digest: str
    control_profile_ref: str
    control_profile_digest: str
    deployed_by_ref: str
    verified_at: datetime
    evidence_refs: tuple[str, ...]
    runtime_status: Literal["reference-deployed", "running", "stopped", "unknown"]
    telemetry_status: Literal["unknown", "fresh", "stale"] = "unknown"
    lineage_refs: tuple[str, ...]
    deployment_status: Literal["current", "superseded"] = "current"
    health_status: str = "unknown"
    health_observed_at: datetime | None = None
    freshness_seconds: int | None = None
    setup_snapshot: AgenticSystemManifest | None = None
    delivery_setup_snapshot: BuildSetupSnapshot | None = None
    marketplace_lineage_snapshot: dict[str, Any] = Field(default_factory=dict)
    runtime_owner_ref: str | None = None
    runtime_location_ref: str | None = None
    runtime_observed_at: datetime | None = None
    runtime_expires_at: datetime | None = None
    runtime_observation_ref: str | None = None
    runtime_source: str | None = None
    runtime_agent_refs: tuple[str, ...] = ()
    runtime_evidence_refs: tuple[str, ...] = ()


class RetentionItem(ImmutableSchema):
    ref: str
    kind: Literal["candidate", "deployment-review"]
    state: str
    disposition: Literal["keep", "archive", "protected"]
    reasons: tuple[str, ...] = ()


class RetentionPreview(ImmutableSchema):
    preview_digest: str
    keep_per_column: int = 2
    items: tuple[RetentionItem, ...]
    archived_refs: tuple[str, ...] = ()


class RetentionRequest(ImmutableSchema):
    preview_digest: str = Field(pattern=r"^sha256:[0-9a-f]{64}$")


class ArchiveRecord(ImmutableSchema):
    archive_ref: Reference
    object_ref: Reference
    kind: Literal["candidate", "deployment-review"]
    archived_at: datetime
    archived_by_ref: Reference
    reason: str


class CandidateAvailability(ImmutableSchema):
    """CAS fence shared by nomination, planning, and archival."""
    version: int = Field(default=0, ge=0)
    candidate_ref: Reference
    archived: bool = False


class GovernanceFence(ImmutableSchema):
    version: int = Field(default=0, ge=0)
    application_ref: Reference


class RuntimeObservation(ImmutableSchema):
    """Adopter-owned inventory bound to one exact verified deployment."""
    observation_ref: Reference
    candidate_ref: Reference
    deployment_ref: Reference | None = None
    target_ref: Reference
    application_ref: Reference
    environment: Reference
    agent_refs: tuple[Reference, ...] = ()
    runtime_status: Literal["running", "stopped", "unknown"]
    observed_at: AwareDatetime
    expires_at: AwareDatetime
    owner_ref: Reference
    source: Reference
    location_ref: Reference | None = None
    evidence_refs: tuple[Reference, ...] = ()

    @model_validator(mode="after")
    def coherent_inventory(self):
        if self.expires_at <= self.observed_at:
            raise ValueError("Runtime observation expiry must follow its observation time")
        if len(self.agent_refs) != len(set(self.agent_refs)):
            raise ValueError("Runtime agent references must be unique")
        return self
