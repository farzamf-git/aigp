"""Closed, versioned contracts for scoped application onboarding.

These records describe intent and evidence. None of them confer provider
authority, and publication never implies that ordinary traffic is admitted.
"""

from __future__ import annotations

import math
from datetime import UTC, datetime
from typing import Annotated, Literal

from pydantic import (
    AwareDatetime,
    Field,
    StrictBool,
    StrictInt,
    field_validator,
    model_serializer,
    model_validator,
)

from agentic_harness.shared.contracts import ImmutableSchema
from aigp_console_api.contracts import Reference
from aigp_console_api.onboarding.canonical import canonical_bytes as canonical_bytes
from aigp_console_api.onboarding.canonical import content_digest as content_digest
from aigp_console_api.onboarding.workflow_windows import ORDINARY_WORKFLOW_WINDOW_SECONDS

Digest = Annotated[str, Field(pattern=r"^sha256:[0-9a-f]{64}$")]
Revision = Annotated[StrictInt, Field(ge=0)]
PositiveRevision = Annotated[StrictInt, Field(ge=1)]
SafeCode = Annotated[str, Field(min_length=1, max_length=128, pattern=r"^[a-zA-Z0-9_.:-]+$")]
Environment = Annotated[str, Field(pattern=r"^environment:[A-Za-z0-9_.:-]+$", max_length=512)]
Purpose = Literal["bootstrap", "contract_publication", "registration", "activation", "retirement", "compensation", "runtime_routing"]


def bounded_json(value, *, depth: int = 0) -> None:
    """Raise ValueError unless the value is finite JSON with string keys, at most 64 levels deep."""
    if depth > 64:
        raise ValueError("JSON exceeds the supported depth")
    if isinstance(value, dict):
        for key, item in value.items():
            if not isinstance(key, str):
                raise ValueError("JSON keys must be strings")
            bounded_json(item, depth=depth + 1)
    elif isinstance(value, (list, tuple)):
        for item in value:
            bounded_json(item, depth=depth + 1)
    elif isinstance(value, float) and not math.isfinite(value):
        raise ValueError("JSON numbers must be finite")


# Common header of every stored onboarding record: ref, scope, revision and audit times.
class ModelHeader(ImmutableSchema):
    schema_version: Literal["aigp.onboarding.v1"] = "aigp.onboarding.v1"
    ref: Reference
    scope_ref: Reference
    revision: PositiveRevision = 1
    created_at: AwareDatetime
    created_by_ref: Reference
    updated_at: AwareDatetime
    updated_by_ref: Reference

    @field_validator("created_at", "updated_at")
    @classmethod
    def utc(cls, value: datetime) -> datetime:
        """Normalise a timestamp to UTC."""
        return value.astimezone(UTC)

    @model_validator(mode="after")
    def ordered_times(self):
        """Refuse an update time before the creation time."""
        if self.updated_at < self.created_at:
            raise ValueError("updated_at precedes creation")
        return self


# A content-addressed artifact: reference, digest, media type and size.
class ArtifactRef(ImmutableSchema):
    artifact_ref: Reference
    digest: Digest
    media_type: Annotated[str, Field(min_length=1, max_length=128)]
    size_bytes: Annotated[StrictInt, Field(ge=0, le=16 * 1024 * 1024)]
    schema_ref: Reference
    publisher_ref: Reference
    signature_ref: Reference | None = None


# The approved source repository, revision and SDK release a draft builds from.
class SourceBinding(ImmutableSchema):
    repository_ref: Reference
    revision: Annotated[str, Field(min_length=1, max_length=256)]
    source_artifact: ArtifactRef
    source_policy_ref: Reference
    sdk_release_ref: Reference


# One platform service allocated to an application, with its binding state.
class ServiceAllocation(ImmutableSchema):
    service_ref: Reference
    allocation_ref: Reference
    application_entry_ref: Reference
    owner_ref: Reference
    allocation_policy_ref: Reference
    binding_revision: PositiveRevision
    state: Literal["reserved", "verified", "released"]
    provider_binding_ref: Reference | None = None

    @model_validator(mode="after")
    def verified_handle(self):
        """Refuse a verified allocation that has no provider binding."""
        if self.state == "verified" and self.provider_binding_ref is None:
            raise ValueError("Verified allocation requires an actual provider binding")
        return self


# An output one planned effect produces for another effect to consume.
class PlannedOutputRef(ImmutableSchema):
    producing_effect_id: SafeCode
    owner: SafeCode
    output_key: SafeCode
    expected_schema_ref: Reference
    consumer_field_path: Reference
    resolution_policy_ref: Reference


# One observed subject a plan depends on, with the fence that detects its change.
class ReadSetSubject(ImmutableSchema):
    subject_ref: Reference
    subject_kind: SafeCode
    logical_revision: Revision | None = None
    digest: Digest | None = None
    provider_version: Annotated[str, Field(min_length=1, max_length=512)] | None = None
    observed_at: AwareDatetime
    expires_at: AwareDatetime | None = None
    invalidation_rule_ref: Reference
    unsupported_precondition_policy_ref: Reference | None = None

    @model_validator(mode="after")
    def authoritative_fence(self):
        """Require at least one fence value and an expiry after the observation."""
        if all(value is None for value in (
            self.logical_revision, self.digest, self.provider_version,
            self.unsupported_precondition_policy_ref,
        )):
            raise ValueError("Read-set subject lacks an authoritative fence")
        if self.expires_at is not None and self.expires_at <= self.observed_at:
            raise ValueError("Read-set expiry must follow observation")
        return self


# Reference to an effect's owner-schema payload artifact.
class EffectPayloadRef(ImmutableSchema):
    kind: SafeCode
    owner_schema_ref: Reference
    owner_schema_version: Annotated[str, Field(min_length=1, max_length=128)]
    input_artifact: ArtifactRef


# What must still hold before an effect runs: receipts, grants, read set and target epoch.
class EffectPrecondition(ImmutableSchema):
    ownership_receipt_ref: Reference
    required_grant_actions: tuple[SafeCode, ...] = Field(min_length=1, max_length=32)
    read_set_subject_refs: tuple[Reference, ...] = Field(default=(), max_length=256)
    target_epoch: Revision
    provider_precondition_artifact: ArtifactRef | None = None
    conflict_policy_ref: Reference


# A check that must pass on a subject before the plan counts as verified.
class VerificationRequirement(ImmutableSchema):
    check_id: SafeCode
    check_version: Annotated[str, Field(min_length=1, max_length=128)]
    owner: SafeCode
    subject_binding_ref: Reference
    subject_digest: Digest
    required: StrictBool = True
    freshness_policy_ref: Reference
    evidence_schema_ref: Reference
    verification_adapter_ref: Reference


# How a plan's owned effects are reversed.
class CompensationPolicy(ImmutableSchema):
    mode: Literal["none", "conditional", "separately_approved"]
    owned_effect_ids: tuple[SafeCode, ...] = Field(default=(), max_length=128)
    expected_postcondition_rule_ref: Reference
    compensation_payload_refs: tuple[EffectPayloadRef, ...] = Field(default=(), max_length=128)
    current_authority_required: StrictBool = True

    @model_validator(mode="after")
    def authority_required(self):
        """Refuse a compensation policy that does not require current authority."""
        if not self.current_authority_required:
            raise ValueError("Compensation always requires current authority")
        return self


# Plan subject for bootstrap: the input bundle and its declared outputs.
class BootstrapInputBundleRef(ImmutableSchema):
    kind: Literal["bootstrap-input-bundle"]
    input_artifact: ArtifactRef
    approved_source_binding: SourceBinding
    declared_output_refs: tuple[PlannedOutputRef, ...] = Field(default=(), max_length=128)
    quarantine_policy_ref: Reference


# Plan subject for contract publication: schema and validator manifests.
class ContractPublicationBundleRef(ImmutableSchema):
    kind: Literal["contract-publication-bundle"]
    approved_source_binding: SourceBinding
    schema_manifest: ArtifactRef
    validator_manifest: ArtifactRef
    contract_policy_ref: Reference
    source_model_ci_attestation_ref: Reference


# Plan subject naming an effective binding snapshot by ref and digest.
class EffectiveBindingSnapshotRef(ImmutableSchema):
    kind: Literal["effective-binding-snapshot"]
    snapshot_ref: Reference
    snapshot_digest: Digest


# Plan subject for runtime routing: the input artifact and runtime binding.
class RuntimeRoutingSubjectRef(ImmutableSchema):
    kind: Literal["runtime-routing-input"]
    input_artifact: ArtifactRef
    runtime_binding_ref: Reference


# Plan subject for compensation: the original plan, its owned effects and observations.
class CompensationSubjectRef(ImmutableSchema):
    kind: Literal["compensation-subject"]
    original_plan_ref: Reference
    original_plan_digest: Digest
    original_operation_ref: Reference
    owned_effect_refs: tuple[Reference, ...] = Field(min_length=1, max_length=128)
    recorded_postcondition_verification_refs: tuple[Reference, ...] = Field(max_length=128)
    current_target_observation_refs: tuple[Reference, ...] = Field(min_length=1, max_length=128)
    compensation_artifact: ArtifactRef
    retention_policy_ref: Reference


# Plan subject for retirement: the environment binding, its inventory and policies.
class RetirementSubjectRef(ImmutableSchema):
    kind: Literal["retirement-subject"]
    environment_binding_ref: Reference
    environment_binding_revision: PositiveRevision
    owned_inventory: ArtifactRef
    outstanding_operation_refs: tuple[Reference, ...] = Field(default=(), max_length=128)
    drain_policy_ref: Reference
    financial_reconciliation_policy_ref: Reference
    retention_policy_ref: Reference
    latest_snapshot_ref: Reference | None = None
    readiness_ref: Reference | None = None


PlanSubject = Annotated[
    BootstrapInputBundleRef | ContractPublicationBundleRef | EffectiveBindingSnapshotRef
    | CompensationSubjectRef | RetirementSubjectRef | RuntimeRoutingSubjectRef,
    Field(discriminator="kind"),
]


# One effect in a plan: owner, adapter, action, target, dependencies and payload.
class PlannedEffect(ImmutableSchema):
    effect_id: SafeCode
    owner: SafeCode
    adapter_ref: Reference
    adapter_version: Annotated[str, Field(min_length=1, max_length=128)]
    action: SafeCode
    target_binding_ref: Reference
    dependency_ids: tuple[SafeCode, ...] = Field(default=(), max_length=128)
    payload: EffectPayloadRef
    precondition: EffectPrecondition
    desired_postcondition_digest: Digest


# An application registered for onboarding, with its owner and classification.
class ApplicationRegistration(ModelHeader):
    organisation_ref: Reference
    application_ref: Annotated[str, Field(pattern=r"^application:[A-Za-z0-9_.:-]+$", max_length=512)]
    display_name: Annotated[str, Field(min_length=1, max_length=256)]
    use_case_ref: Reference
    owner_ref: Reference
    security_domain_ref: Reference
    data_classification_ref: Reference
    source_repository_ref: Reference
    environment_refs: tuple[Environment, ...] = Field(min_length=1, max_length=32)
    registration_state: Literal["allocated", "active", "retiring", "retired"] = "allocated"


class ApplicationWorkspaceMetadata(ImmutableSchema):
    """Declared public workspace labels, never grants or provider observations.

    Embed this projection in the allocation's binding write. Readers with the
    exact composite grant do not need organisation-directory/source access.
    """

    application_ref: Annotated[str, Field(pattern=r"^application:[A-Za-z0-9_.:-]+$", max_length=512)]
    environment: Environment
    scope_ref: Reference
    display_name: Annotated[str, Field(min_length=1, max_length=256)]
    use_case_ref: Reference
    owner_ref: Reference


# An application's binding to one environment and the platform baseline it uses.
class EnvironmentBinding(ModelHeader):
    # Resource revision fences every write; generation advances only when the
    # trusted desired binding changes. Observations never advance generation.
    desired_generation: PositiveRevision = 1
    security_domain_ref: Reference | None = None
    application_ref: Reference
    environment: Environment
    environment_policy_ref: Reference
    platform_baseline_ref: Reference
    platform_baseline_version: PositiveRevision
    platform_baseline_digest: Digest
    application_baseline_ref: Reference
    application_baseline_version: PositiveRevision
    application_baseline_digest: Digest
    service_allocations: tuple[ServiceAllocation, ...] = Field(default=(), max_length=128)
    source_policy_ref: Reference
    admission_ref: Reference
    workspace_metadata: ApplicationWorkspaceMetadata | None = None

    @model_validator(mode="after")
    def scoped_public_metadata(self):
        """Refuse workspace metadata that names another application or environment."""
        if self.workspace_metadata is not None and (
            self.workspace_metadata.application_ref, self.workspace_metadata.environment,
            self.workspace_metadata.scope_ref,
        ) != (self.application_ref, self.environment, self.scope_ref):
            raise ValueError("Public workspace metadata belongs to another application/environment scope")
        return self


# Request body that creates an onboarding draft.
class DraftCreatePayload(ImmutableSchema):
    source_revision: Annotated[str, Field(min_length=1, max_length=256)]
    sdk_release_ref: Reference
    selected_capability_ids: tuple[SafeCode, ...] = Field(min_length=1, max_length=29)
    system_manifest_ref: Reference
    owner_configuration_draft_refs: tuple[Reference, ...] = Field(default=(), max_length=29)
    requested_service_refs: tuple[Reference, ...] = Field(default=(), max_length=128)
    partner_mode: Literal["controlled", "approved_real", "not_applicable"]

    @field_validator("selected_capability_ids", "owner_configuration_draft_refs", "requested_service_refs")
    @classmethod
    def no_duplicates(cls, values):
        """Refuse duplicate references."""
        if len(values) != len(set(values)):
            raise ValueError("References must be unique")
        return values


# An editable onboarding draft for one application environment.
class OnboardingDraft(ModelHeader):
    application_ref: Reference
    environment: Environment
    values: DraftCreatePayload
    draft_state: Literal["editing", "validated", "superseded", "abandoned"] = "editing"
    validation_ref: Reference | None = None


# The compiled, digest-bound binding a plan is built from.
class EffectiveBindingSnapshot(ModelHeader):
    draft_ref: Reference
    draft_revision: PositiveRevision
    source_revision: str
    sdk_release_ref: Reference
    compiler_version: str
    canonical_artifact: ArtifactRef
    system_digest: Digest
    effective_control_digest: Digest
    configuration_digest: Digest
    contract_manifest_digest: Digest
    reference_digest: Digest
    parent_provenance: tuple[ReadSetSubject, ...] = Field(max_length=256)
    resolved_bindings: tuple[ServiceAllocation, ...] = Field(max_length=128)
    secret_reference_policy_ref: Reference
    read_set: tuple[ReadSetSubject, ...] = Field(max_length=256)
    snapshot_digest: Digest

    @model_validator(mode="after")
    def all_outputs_verified(self):
        """Refuse a snapshot with any unverified resolved binding."""
        if any(value.state != "verified" for value in self.resolved_bindings):
            raise ValueError("Final snapshot requires verified bindings")
        return self


# A digest-bound plan of effects, read set, verifications and compensation for one purpose.
class OnboardingPlan(ModelHeader):
    purpose: Purpose
    subject: PlanSubject
    allow_removals: StrictBool = False
    allow_replacements: StrictBool = False
    read_set: tuple[ReadSetSubject, ...] = Field(default=(), max_length=256)
    effects: tuple[PlannedEffect, ...] = Field(max_length=128)
    verification_requirements: tuple[VerificationRequirement, ...] = Field(default=(), max_length=128)
    compensation_policy: CompensationPolicy
    expires_at: AwareDatetime
    plan_digest: Digest
    issuer_ref: Reference

    @model_validator(mode="after")
    def valid_plan(self):
        """Check subject kind against purpose, expiry window, unique effect IDs and an acyclic dependency graph."""
        matching = {
            "bootstrap": "bootstrap-input-bundle",
            "contract_publication": "contract-publication-bundle",
            "registration": "effective-binding-snapshot",
            "activation": "effective-binding-snapshot",
            "compensation": "compensation-subject",
            "retirement": "retirement-subject",
            "runtime_routing": "runtime-routing-input",
        }
        if self.subject.kind != matching[self.purpose]:
            raise ValueError("Plan purpose does not match its subject")
        if self.expires_at <= self.created_at:
            raise ValueError("Plan expiry must follow creation")
        if (self.issuer_ref == "issuer:aigp-console-onboarding"
                and (self.expires_at - self.created_at).total_seconds()
                > ORDINARY_WORKFLOW_WINDOW_SECONDS):
            raise ValueError("Console onboarding plan exceeds twenty minutes")
        effects = {value.effect_id: value for value in self.effects}
        if len(effects) != len(self.effects):
            raise ValueError("Effect IDs must be unique")
        visited, visiting = set(), set()

        def visit(effect_id):
            if effect_id not in effects or effect_id in visiting:
                raise ValueError("Effect dependency graph is missing a node or cyclic")
            if effect_id in visited:
                return
            visiting.add(effect_id)
            for dependency in effects[effect_id].dependency_ids:
                visit(dependency)
            visiting.remove(effect_id)
            visited.add(effect_id)

        for effect_id in effects:
            visit(effect_id)
        return self

    def content(self):
        """Return the plan as JSON without its digest, the input to the digest."""
        return self.model_dump(mode="json", exclude={"plan_digest"})


# The current state of a plan: approval, operation and invalidation.
class PlanStatus(ModelHeader):
    plan_ref: Reference
    plan_digest: Digest
    state: Literal["ready", "approved", "applying", "completed", "rejected", "invalidated", "expired"] = "ready"
    approval_ref: Reference | None = None
    operation_ref: Reference | None = None
    invalidated_reason_code: SafeCode | None = None
    eligibility_verification_refs: tuple[Reference, ...] = ()


# One approved execution of a plan.
class OnboardingOperation(ModelHeader):
    plan_ref: Reference
    plan_digest: Digest
    command_digest: Digest
    command_key_ref: Reference
    requested_by_ref: Reference
    execution_grant_ref: Reference
    job_ref: Reference
    state: Literal["queued", "running", "waiting_provider", "reconciliation_required", "succeeded", "failed", "cancelled"] = "queued"
    effect_refs: tuple[Reference, ...] = ()
    failure_code: SafeCode | None = None
    evidence_refs: tuple[Reference, ...] = ()


# The job that runs an operation.
class OnboardingJob(ModelHeader):
    operation_ref: Reference
    state: Literal["queued", "running", "waiting_provider", "reconciliation_required",
                   "succeeded", "failed", "cancelled"] = "queued"


# The recorded state of one effect within an operation.
class EffectRecord(ModelHeader):
    operation_ref: Reference
    effect_id: SafeCode
    owner: SafeCode
    adapter_ref: Reference
    adapter_version: str
    action: SafeCode
    target_binding_ref: Reference
    dependency_ids: tuple[SafeCode, ...]
    precondition: EffectPrecondition
    desired_postcondition_digest: Digest
    target_epoch: Revision
    state: Literal["planned", "dispatching", "waiting_provider", "uncertain", "applied", "verified", "failed", "cancelled"] = "planned"
    provider_operation_ref: Reference | None = None
    dispatch_at: AwareDatetime | None = None
    observed_at: AwareDatetime | None = None
    postcondition_digest: Digest | None = None
    verification_refs: tuple[Reference, ...] = ()
    failure_verification_ref: Reference | None = None
    failure_evidence_artifact: ArtifactRef | None = None
    terminal_disposition: Literal["acceptance_not_established"] | None = Field(
        default=None, json_schema_extra={"x-omit-if-null": True})

    @model_serializer(mode="wrap")
    def preserve_historical_terminal_wire(self, handler):
        """Leave terminal_disposition out when unset, so historical records serialise unchanged."""
        value = handler(self)
        if value.get("terminal_disposition") is None:
            value.pop("terminal_disposition", None)
        return value


# A provider operation an effect started and its last observation.
class ExternalOperationRecord(ModelHeader):
    effect_ref: Reference
    provider_profile_ref: Reference
    external_operation_ref: Reference
    request_digest: Digest
    poll_policy_ref: Reference
    last_observation: SafeCode | None = None
    next_check_at: AwareDatetime | None = None
    terminal_outcome: Literal["succeeded", "failed", "unavailable"] | None = None


# The grant that lets an actor run an approved plan's effects in a time window.
class ExecutionGrantRef(ModelHeader):
    grant_ref: Reference
    issuer_ref: Reference
    approved_plan_ref: Reference
    approved_plan_digest: Digest
    actor_ref: Reference
    allowed_effect_refs: tuple[Reference, ...] = Field(max_length=128)
    not_before: AwareDatetime
    expires_at: AwareDatetime
    revocation_ref: Reference | None = None
    revocation_status: Literal["current", "revoked"] = "current"
    authorization_evidence_ref: Reference

# The outcome of one verification check on a subject.
class VerificationRecord(ModelHeader):
    subject_ref: Reference
    subject_digest: Digest
    check_id: SafeCode
    check_version: str
    source: SafeCode
    outcome: Literal["passed", "failed", "unavailable", "unsupported"]
    observed_at: AwareDatetime
    expires_at: AwareDatetime
    evidence_artifact: ArtifactRef
    coverage: Annotated[str, Field(min_length=1, max_length=1024)]
    reason_code: SafeCode | None = None

    @model_validator(mode="after")
    def ordered_evidence_time(self):
        """Refuse an expiry at or before the observation time."""
        if self.expires_at <= self.observed_at:
            raise ValueError("Verification expiry must follow its observation")
        return self


class TerminalFailureObservation(ImmutableSchema):
    """Independent terminal owner resolution, never an incomplete success check."""

    schema_version: Literal["aigp.provider-terminal-failure.v1"]
    scope_ref: Reference
    operation_ref: Reference
    effect_ref: Reference
    plan_ref: Reference
    plan_digest: Digest
    command_digest: Digest
    target_binding_ref: Reference
    target_epoch: PositiveRevision
    desired_postcondition_digest: Digest
    owner: SafeCode
    adapter_ref: Reference
    adapter_version: Annotated[str, Field(min_length=1, max_length=128)]
    native_operation_ref: Reference
    reason_code: SafeCode
    source: SafeCode
    observed_at: AwareDatetime
    expires_at: AwareDatetime
    owner_obligations_resolved: StrictBool
    accounting_obligations_resolved: StrictBool

    @model_validator(mode="after")
    def bounded_evidence_time(self):
        """Require the evidence window to be positive and within the ordinary workflow window."""
        if not 0 < (self.expires_at - self.observed_at).total_seconds() <= ORDINARY_WORKFLOW_WINDOW_SECONDS:
            raise ValueError("Terminal failure evidence requires bounded fresh read-back")
        return self


# A stored terminal failure observation and its evidence artifact.
class TerminalFailureRecord(ModelHeader):
    observation: TerminalFailureObservation
    evidence_artifact: ArtifactRef


class TerminalNonAcceptanceObservation(ImmutableSchema):
    """Known successful dispatch/accounting, independently unverified delivery."""

    schema_version: Literal["aigp.acceptance-terminal-nonacceptance.v1"]
    disposition: Literal["acceptance_not_established"]
    native_outcome: Literal["succeeded"]
    accounting_status: Literal["settled"]
    scope_ref: Reference
    operation_ref: Reference
    effect_ref: Reference
    plan_ref: Reference
    plan_digest: Digest
    command_digest: Digest
    snapshot_ref: Reference
    snapshot_digest: Digest
    source_subject_ref: Reference
    source_revision: Annotated[str, Field(min_length=1, max_length=256)]
    sdk_release_ref: Reference
    snapshot_configuration_digest: Digest
    recovery_reader_digest: Digest
    recovery_configuration_digest: Digest
    target_binding_ref: Reference
    target_epoch: PositiveRevision
    desired_postcondition_digest: Digest
    owner: SafeCode
    adapter_ref: Reference
    adapter_version: Annotated[str, Field(min_length=1, max_length=128)]
    native_operation_ref: Reference
    captured_response_digest: Digest
    reason_code: Annotated[str, Field(
        min_length=1, max_length=128, pattern=r"^acceptance_[a-zA-Z0-9_.:-]+$")]
    source: SafeCode
    observed_at: AwareDatetime
    expires_at: AwareDatetime
    dispatch_quiescent: StrictBool
    accounting_obligations_resolved: StrictBool
    pending_delivery_obligations_preserved: StrictBool

    @model_validator(mode="after")
    def bounded_read_back(self):
        """Require the read-back window to be positive and within the ordinary workflow window."""
        if not 0 < (self.expires_at - self.observed_at).total_seconds() <= ORDINARY_WORKFLOW_WINDOW_SECONDS:
            raise ValueError("Terminal nonacceptance requires bounded fresh read-back")
        return self


# A stored terminal non-acceptance observation and its evidence artifact.
class TerminalNonAcceptanceRecord(ModelHeader):
    observation: TerminalNonAcceptanceObservation
    evidence_artifact: ArtifactRef


# One status condition of a binding, Kubernetes-style.
class LifecycleCondition(ImmutableSchema):
    type: Literal["OrdinaryTrafficVerified"]
    status: Literal["True", "False", "Unknown"]
    observed_generation: PositiveRevision | None
    last_transition_time: AwareDatetime
    reason_code: SafeCode
    observed_at: AwareDatetime | None = None
    valid_until: AwareDatetime | None = None


class RetirementReadiness(ModelHeader):
    """Server-owned finalization proof, never inferred from descriptor labels."""
    environment_binding_ref: Reference
    environment_binding_revision: PositiveRevision
    desired_generation: PositiveRevision
    owned_inventory_digest: Digest
    workflow_drain_verification_ref: Reference
    human_work_verification_ref: Reference
    financial_reconciliation_verification_ref: Reference
    retention_verification_ref: Reference
    owned_inventory_verification_ref: Reference


# Whether an application environment is admitted for traffic and on which release.
class ApplicationAdmission(ModelHeader):
    application_ref: Reference
    environment: Environment
    state: Literal["quarantined", "active", "blocked", "draining", "retired"] = "quarantined"
    active_release_binding_ref: Reference | None = None
    activation_plan_ref: Reference | None = None
    activation_plan_digest: Digest | None = None
    verification_refs: tuple[Reference, ...] = ()
    observed_generation: PositiveRevision | None = None
    policy_ref: Reference
    last_transition_reason: SafeCode


class AllocationPolicy(ImmutableSchema):
    """Trusted deployment configuration, never a client-writeable grant."""
    policy_ref: Reference
    organisation_ref: Reference
    environment: Environment
    security_domain_ref: Reference
    permitted_owner_refs: tuple[Reference, ...]
    permitted_repository_refs: tuple[Reference, ...]
    permitted_data_classification_refs: tuple[Reference, ...]
    platform_baseline_ref: Reference
    platform_baseline_version: PositiveRevision
    platform_baseline_digest: Digest
    source_policy_ref: Reference
    application_ref: Reference | None = None
    scope_ref: Reference | None = None


# Request body that allocates an application and its services.
class AllocationPayload(ImmutableSchema):
    organisation_ref: Reference
    display_name: Annotated[str, Field(min_length=1, max_length=256)]
    use_case_ref: Reference
    owner_ref: Reference
    security_domain_ref: Reference
    data_classification_ref: Reference
    source_repository_ref: Reference
    environment_refs: tuple[Environment, ...] = Field(min_length=1, max_length=32)
    # Explicit approved choices disambiguate several application profiles in
    # the same organisation/environment. A policy reference never grants access.
    allocation_policy_refs: tuple[Reference, ...] = Field(default=(), max_length=32)

    @model_validator(mode="after")
    def unique_policy_choices(self):
        """Refuse duplicate allocation policy references."""
        if len(self.allocation_policy_refs) != len(set(self.allocation_policy_refs)):
            raise ValueError("Allocation policy references must be unique")
        return self


# Request body that creates a plan.
class PlanCreatePayload(ImmutableSchema):
    purpose: Purpose
    subject: PlanSubject
    allow_removals: StrictBool = False
    allow_replacements: StrictBool = False


# Request body that approves or rejects a plan digest.
class ApprovalPayload(ImmutableSchema):
    plan_digest: Digest
    decision: Literal["approve", "reject"]
    reason_code: SafeCode


# Request body that applies an approved plan digest.
class ApplyPayload(ImmutableSchema):
    plan_digest: Digest
    approval_ref: Reference


# Request body that starts a reconciliation.
class ReconcilePayload(ImmutableSchema):
    mode: Literal["read_back_only", "resume_polling"]


# Request body that validates a draft against a source attestation.
class ValidatePayload(ImmutableSchema):
    source_attestation_ref: Reference | None = None


# Versioned wrapper for every mutation: expected revision, subject and payload.
class MutationEnvelope[PayloadT](ImmutableSchema):
    schema_version: Literal["aigp.onboarding.v1"]
    expected_revision: Revision
    subject_ref: Reference | None = None
    payload: PayloadT


# The stored result of a command, replayed for a repeated request.
class CommandResult(ModelHeader):
    action: SafeCode
    actor_ref: Reference
    request_digest: Digest
    result_kind: SafeCode
    result_ref: Reference
    result_json: Annotated[str, Field(max_length=32 * 1024)] | None = None
    result_artifact: ArtifactRef | None = None

    @model_validator(mode="after")
    def detached_response(self):
        """Require exactly one of result_json and result_artifact."""
        if (self.result_json is None) == (self.result_artifact is None):
            raise ValueError("Command needs exactly one detached response")
        return self


# One ordered event in an operation's history.
class OperationEvent(ModelHeader):
    operation_ref: Reference
    sequence: PositiveRevision
    event_type: SafeCode
    reason_code: SafeCode
    evidence_ref: Reference | None = None


# Outbox row that dispatches an operation.
class DispatchOutbox(ModelHeader):
    operation_ref: Reference
    delivered: StrictBool = False
    attempts: Revision = 0


# Outbox row that dispatches a reconciliation.
class ReconciliationOutbox(DispatchOutbox):
    expected_operation_revision: PositiveRevision
    mode: Literal["read_back_only", "resume_polling"]
    request_digest: Digest
    requested_by_ref: Reference


# The epoch fence that serialises effects on one target.
class TargetFence(ModelHeader):
    target_binding_ref: Reference
    epoch: Revision
    operation_ref: Reference | None = None
    effect_ref: Reference | None = None
    unresolved: StrictBool = False


# A recorded approval decision on a plan digest.
class OnboardingApproval(ModelHeader):
    plan_ref: Reference
    plan_digest: Digest
    decision: Literal["approve", "reject"]
    reason_code: SafeCode
    authorization_evidence_ref: Reference
    separation_of_duties: str | None = Field(default=None, max_length=64)  # "off (demo)": the preparer approved


# Read view of one service's state.
class ServiceProjection(ModelHeader):
    owner: SafeCode
    display_name: str
    state: Literal["configured", "verified", "unavailable", "stale"]
    policy_ref: Reference
    observation_ref: Reference | None = None


# Index from application environment to its binding and scope.
class ScopeBindingIndex(ModelHeader):
    application_ref: Reference
    environment: Environment
    environment_binding_ref: Reference
    binding_scope_ref: Reference


# An artifact and the read actions it requires.
class ArtifactInventory(ModelHeader):
    artifact: ArtifactRef
    required_read_actions: tuple[SafeCode, ...] = Field(
        default=("onboarding:artifact:read",), min_length=1, max_length=8,
    )


# Read view of a plan before it is stored.
class PlanPreview(ImmutableSchema):
    read_set: tuple[ReadSetSubject, ...] = Field(default=(), max_length=256)
    effects: tuple[PlannedEffect, ...] = Field(max_length=128)
    verification_requirements: tuple[VerificationRequirement, ...] = Field(default=(), max_length=128)
    compensation_policy: CompensationPolicy


# One page of list results with the next cursor.
class OnboardingPage[ItemT](ImmutableSchema):
    items: tuple[ItemT, ...] = Field(max_length=100)
    next_cursor: str | None = None


# Read view of a binding, its admission and conditions.
class BindingSummary(ImmutableSchema):
    binding: EnvironmentBinding
    admission: ApplicationAdmission
    conditions: tuple[LifecycleCondition, ...]
    evidence_class: Literal["configured"] = "configured"
    ordinary_traffic_verified: StrictBool


# Read view of a plan, its status and eligibility.
class PlanProjection(ImmutableSchema):
    plan: OnboardingPlan
    status: PlanStatus
    status_revision: PositiveRevision
    eligibility: Literal["ready", "approved", "rejected", "applying", "completed", "invalidated", "expired"]


# Read view of an operation and its effects.
class OperationProjection(ImmutableSchema):
    operation: OnboardingOperation
    status_revision: PositiveRevision
    effects: tuple[EffectRecord, ...] = Field(max_length=128)
    undispatched_effect_refs: tuple[Reference, ...] = Field(max_length=128)


def changed(record, actor_ref: str, **updates):
    """Revalidate updates and detach nested data before incrementing a revision."""
    values = record.model_dump(mode="json")
    values.update(updates, revision=record.revision + 1,
                  updated_at=datetime.now(UTC), updated_by_ref=actor_ref)
    return type(record).model_validate(values)
