"""Owner-scoped coordination contracts; historical onboarding models stay unchanged."""

from __future__ import annotations

from datetime import datetime
from typing import Annotated, Literal

from pydantic import AwareDatetime, Field, StrictBool, model_serializer, model_validator

from agentic_harness.shared.contracts import ImmutableSchema
from aigp_console_api.contracts import Reference
from aigp_console_api.onboarding.native_budget_transition import NativeBudgetCounterBaseline
from aigp_console_api.onboarding.workflow_windows import ORDINARY_WORKFLOW_WINDOW_SECONDS
from aigp_console_api.onboarding_contracts import (
    ArtifactRef,
    Digest,
    Environment,
    ModelHeader,
    PositiveRevision,
    ReadSetSubject,
    Revision,
    SafeCode,
    content_digest,
)


class CoordinationBinding(ImmutableSchema):
    """Stable owner-resolved identity, independent of release/plan/attempt."""

    schema_version: Literal["aigp.coordination-binding.v1"] = "aigp.coordination-binding.v1"
    domain: Literal["application-acceptance", "shared-infrastructure"]
    security_domain_ref: Reference
    shared_resource_ref: Reference
    application_ref: Reference | None = None
    environment: Environment | None = None
    scope_ref: Reference | None = None
    workload_client_ref: Reference | None = None
    tool_binding_ref: Reference | None = None

    @model_validator(mode="after")
    def exact_domain(self):
        scoped = (
            self.application_ref, self.environment, self.scope_ref,
            self.workload_client_ref, self.tool_binding_ref,
        )
        if self.domain == "application-acceptance":
            if any(value is None for value in scoped):
                raise ValueError("Acceptance coordination requires the exact application/client/tool")
        elif any(value is not None for value in scoped):
            raise ValueError("Infrastructure identity cannot vary by application/client/tool")
        return self

    @property
    def identity_material(self) -> dict[str, str]:
        values = dict(domain=self.domain, security_domain_ref=self.security_domain_ref,
                      shared_resource_ref=self.shared_resource_ref)
        if self.domain == "application-acceptance":
            values.update(
                application_ref=self.application_ref, environment=self.environment,
                scope_ref=self.scope_ref, workload_client_ref=self.workload_client_ref,
                tool_binding_ref=self.tool_binding_ref,
            )
        return values

    @property
    def identity(self) -> str:
        return "coordination:" + self.domain + ":" + content_digest(
            self.identity_material
        ).removeprefix("sha256:")


class CoordinationRecordFence(ImmutableSchema):
    """Exact record content and revision; only owner-approved keys are loaded."""

    scope_ref: Reference
    kind: Literal[
        "binding", "plan", "plan-status", "operation", "job", "effect", "grant",
        "target", "approval", "external", "snapshot",
    ]
    ref: Reference
    revision: PositiveRevision
    digest: Digest


class LegacyCoordinationSnapshot(ImmutableSchema):
    legacy_scope_ref: Reference
    operation_ref: Reference
    effect_ref: Reference
    plan_ref: Reference
    plan_digest: Digest
    command_digest: Digest
    legacy_target_identity: Reference
    legacy_fence_ref: Reference
    legacy_epoch: Revision
    effect_owner: SafeCode
    effect_action: SafeCode
    effect_kind: SafeCode
    effect_purpose: SafeCode
    adapter_ref: Reference
    adapter_version: Annotated[str, Field(min_length=1, max_length=128)]
    payload_artifact: ArtifactRef
    desired_postcondition_digest: Digest
    records: tuple[CoordinationRecordFence, ...] = Field(min_length=8, max_length=16)

    @model_validator(mode="after")
    def unique_keys(self):
        keys = tuple((value.scope_ref, value.kind, value.ref) for value in self.records)
        if len(set(keys)) != len(keys):
            raise ValueError("A preservation snapshot cannot repeat a record key")
        return self

    @property
    def digest(self):
        return content_digest(self)


class CoordinationOwnerEvidence(ImmutableSchema):
    """Returned only by an installed trusted owner port, never by request JSON."""

    schema_version: Literal["aigp.coordination-owner-evidence.v1"] = (
        "aigp.coordination-owner-evidence.v1"
    )
    scope_ref: Reference
    legacy_snapshot_digest: Digest
    acceptance_binding: CoordinationBinding
    infrastructure_binding: CoordinationBinding
    effect_class: Literal["application-acceptance"]
    classification_verified: StrictBool
    old_dispatch_excluded: StrictBool
    participating_writers_excluded: StrictBool
    legacy_records_preserved: StrictBool
    financial_obligations_preserved: StrictBool
    original_outcome: Literal["unresolved"]
    source_authority_ref: Reference
    source_digest: Digest
    current_configuration_digest: Digest
    obligations_inventory_digest: Digest
    owner_ref: Reference
    evidence_artifact: ArtifactRef
    read_set: tuple[ReadSetSubject, ...] = Field(min_length=1, max_length=32)
    observed_at: AwareDatetime
    expires_at: AwareDatetime
    maintenance_verification_ref: Reference | None = None

    @model_validator(mode="after")
    def exact_domains_and_freshness(self):
        if self.acceptance_binding.domain != "application-acceptance":
            raise ValueError("Owner evidence requires an acceptance binding")
        if self.infrastructure_binding.domain != "shared-infrastructure":
            raise ValueError("Owner evidence requires an infrastructure binding")
        if (
            self.acceptance_binding.shared_resource_ref
            != self.infrastructure_binding.shared_resource_ref
            or self.acceptance_binding.security_domain_ref
            != self.infrastructure_binding.security_domain_ref
        ):
            raise ValueError("Acceptance and infrastructure dependencies must identify the same owner")
        if not 0 < (self.expires_at - self.observed_at).total_seconds() <= ORDINARY_WORKFLOW_WINDOW_SECONDS:
            raise ValueError("Owner evidence must be bounded to twenty minutes")
        refs = tuple(value.subject_ref for value in self.read_set)
        if len(set(refs)) != len(refs):
            raise ValueError("Owner evidence cannot repeat read-set subjects")
        return self


class CoordinationReview(ModelHeader):
    legacy: LegacyCoordinationSnapshot
    owner_evidence: CoordinationOwnerEvidence
    infrastructure_fence: CoordinationRecordFence | None = None
    review_digest: Digest

    def content(self):
        return self.model_dump(mode="json", exclude={"review_digest"})


class CoordinationOwnerGrant(ImmutableSchema):
    """Finite delegated owner permission, independent of the later execution grant."""

    scope_ref: Reference
    review_digest: Digest
    plan_ref: Reference
    plan_digest: Digest
    effect_id: SafeCode
    owner_grant_ref: Reference
    owner_ref: Reference
    source_digest: Digest
    current_configuration_digest: Digest
    evidence_artifact: ArtifactRef
    not_before: AwareDatetime
    expires_at: AwareDatetime

    @model_validator(mode="after")
    def bounded_permission(self):
        if not 0 < (self.expires_at - self.not_before).total_seconds() <= ORDINARY_WORKFLOW_WINDOW_SECONDS:
            raise ValueError("Owner coordination permission must expire within twenty minutes")
        return self


class CoordinationAuthorization(ModelHeader):
    review_ref: Reference
    review_digest: Digest
    acceptance_binding: CoordinationBinding
    plan_ref: Reference
    plan_digest: Digest
    effect_id: SafeCode
    owner: SafeCode
    action: SafeCode
    adapter_ref: Reference
    adapter_version: Annotated[str, Field(min_length=1, max_length=128)]
    desired_postcondition_digest: Digest
    payload_digest: Digest
    owner_grant: CoordinationOwnerGrant
    authorization_evidence_ref: Reference
    authorization_digest: Digest

    def content(self):
        return self.model_dump(mode="json", exclude={"authorization_digest"})


class CoordinationAuthorizationStatus(ModelHeader):
    authorization_ref: Reference
    authorization_digest: Digest
    state: Literal["current", "revoked"] = "current"
    reason_code: SafeCode | None = None


class CoordinationCurrentState(ImmutableSchema):
    """Independent current owner read-back, required again before intent/send."""

    scope_ref: Reference
    review_digest: Digest
    plan_digest: Digest
    owner_grant_ref: Reference
    source_digest: Digest
    current_configuration_digest: Digest
    owner_authority_current: StrictBool
    old_dispatch_excluded: StrictBool
    participating_writers_excluded: StrictBool
    financial_obligations_preserved: StrictBool
    observed_at: AwareDatetime
    expires_at: AwareDatetime

    @model_validator(mode="after")
    def bounded_observation(self):
        if not 0 < (self.expires_at - self.observed_at).total_seconds() <= ORDINARY_WORKFLOW_WINDOW_SECONDS:
            raise ValueError("Current owner read-back must be bounded to twenty minutes")
        return self


class CoordinationDispatchReceipt(ModelHeader):
    """Immutable baselines captured in the exact new intent transaction."""

    operation_ref: Reference
    plan_ref: Reference
    plan_digest: Digest
    effect_ref: Reference
    effect_id: SafeCode
    target_epoch: Revision
    authorization_ref: Reference
    authorization_digest: Digest
    execution_grant_ref: Reference
    source_digest: Digest
    configuration_digest: Digest
    counter_baselines: tuple[NativeBudgetCounterBaseline, ...] = Field(max_length=24)
    receipt_digest: Digest

    def content(self):
        return self.model_dump(mode="json", exclude={"receipt_digest"})

    @model_validator(mode="after")
    def unique_counter_keys(self):
        refs = tuple(value.pin_ref for value in self.counter_baselines)
        keys = tuple((value.table_arn, tuple(sorted(value.key.items())))
                     for value in self.counter_baselines)
        if len(set(refs)) != len(refs) or len(set(keys)) != len(keys):
            raise ValueError("A dispatch receipt cannot repeat a native counter")
        return self


class CoordinationReviewPayload(ImmutableSchema):
    legacy_scope_ref: Reference | None = None
    legacy_operation_ref: Reference
    legacy_effect_ref: Reference
    legacy_target_identity: Reference
    acceptance_binding: CoordinationBinding


class CoordinationAuthorizePayload(ImmutableSchema):
    plan_ref: Reference
    plan_digest: Digest
    effect_id: SafeCode


class CoordinationRevokePayload(ImmutableSchema):
    reason_code: SafeCode


class CoordinationMaintenanceManifest(ImmutableSchema):
    """Optional owner port input; this model itself grants no native authority."""

    infrastructure_binding: CoordinationBinding
    legacy_snapshot_digest: Digest
    manifest_artifact: ArtifactRef
    resource_refs: tuple[Reference, ...] = Field(min_length=1, max_length=32)
    permitted_operation_codes: tuple[SafeCode, ...] = Field(min_length=1, max_length=16)
    changed_field_paths: tuple[Reference, ...] = Field(min_length=1, max_length=32)
    before_configuration_digest: Digest
    expected_configuration_digest: Digest
    expected_source_digest: Digest | None = None
    invariant_digest: Digest

    @model_serializer(mode="wrap")
    def historical_manifest(self, serializer):
        values = serializer(self)
        if self.expected_source_digest is None:
            values.pop("expected_source_digest", None)
        return values

    @model_validator(mode="after")
    def infrastructure_only(self):
        if self.infrastructure_binding.domain != "shared-infrastructure":
            raise ValueError("Maintenance requires the canonical shared infrastructure binding")
        if any(len(set(values)) != len(values) for values in (
            self.resource_refs, self.permitted_operation_codes, self.changed_field_paths,
        )):
            raise ValueError("Maintenance manifest cannot repeat allowed resources or fields")
        return self


def fresh(observed_at: datetime, expires_at: datetime, now: datetime) -> bool:
    return observed_at <= now < expires_at
