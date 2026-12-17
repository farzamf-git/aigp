"""Configuration intent, reviewed rules and detached compilation records."""

from __future__ import annotations

from typing import Annotated, Literal

from pydantic import Field, StrictBool, StrictInt, field_validator

from agentic_harness.shared.contracts import ImmutableSchema
from aigp_console_api.onboarding.contract_models import Digest, DomainRecord, Ref


class FieldRule(ImmutableSchema):
    pointer: Annotated[str, Field(pattern=r"^/")]
    operation: Literal[
        "locked", "allowed_subset", "required_union", "maximum", "minimum",
        "require_true", "strength", "application_value", "retention", "owner_proof",
    ]
    effect: Literal["metadata", "restart", "new_run", "provider_effect", "recertify"]
    nullable: StrictBool = False
    strength_order: tuple[str, ...] = ()
    minimum: int | float | str | None = None
    maximum: int | float | str | None = None
    classification: Literal["public", "sensitive", "secret_reference"] = "public"


class OwnerRuleSet(ImmutableSchema):
    capability: str
    owner_schema_ref: Ref
    adopter_schema_ref: Ref
    revision: StrictInt = Field(ge=1)
    publication_digest: Digest
    rules: tuple[FieldRule, ...] = Field(max_length=1024)


class BindingSlot(ImmutableSchema):
    slot_ref: Ref
    owner: str
    scope_ref: Ref
    expected_resource_type: str
    bootstrap_plan_ref: Ref
    output_key: str
    account_ref: Ref
    region: str
    consumer_pointers: tuple[str, ...] = Field(min_length=1, max_length=32)
    verification_requirement_refs: tuple[Ref, ...] = Field(min_length=1)


class ResolvedBinding(ImmutableSchema):
    slot_ref: Ref
    provider_binding_ref: Ref
    value: str | int | bool
    source_receipt_ref: Ref
    scope_ref: Ref
    account_ref: Ref
    region: str
    resource_type: str
    revision: StrictInt = Field(ge=1)
    digest: Digest
    verification_ref: Ref


class SecretReferencePolicy(ImmutableSchema):
    ref: Ref
    provider_binding_ref: Ref
    purpose: str
    consumer_ref: Ref
    resolver_identity_ref: Ref
    version_selection: Literal["pinned", "refreshable"]
    version_ref: Ref
    refresh_policy_ref: Ref
    retention_dependency_refs: tuple[Ref, ...] = ()


class ConfigurationDraftValues(ImmutableSchema):
    selected_capabilities: tuple[str, ...] = Field(min_length=1, max_length=29)
    owner_schema_refs: dict[str, Ref]
    application_values: dict[str, dict]
    target_binding_ref: Ref
    contract_refs: tuple[Ref, ...] = Field(default=(), max_length=128)
    output_slot_refs: tuple[Ref, ...] = Field(default=(), max_length=128)
    secret_policy_refs: tuple[Ref, ...] = Field(default=(), max_length=128)


class ConfigurationDraft(DomainRecord):
    values: ConfigurationDraftValues


class ConfigurationCompilePayload(ImmutableSchema):
    source_subject_ref: Ref
    parent_read_set_refs: tuple[Ref, ...] = Field(max_length=256)
    target_binding_ref: Ref


class FieldProvenance(ImmutableSchema):
    owner: str
    pointer: str
    origin: Literal["parent", "application", "verified_output"]
    rule_operation: str
    rule_set_digest: Digest
    effect: str
    # Sensitive raw values are deliberately absent from projections.
    inherited: StrictBool
    changed: StrictBool


class CompilationBlocker(ImmutableSchema):
    code: str
    owner: str | None = None
    pointer: str | None = None
    requirement_ref: Ref | None = None


class CompilationArtifact(ImmutableSchema):
    filename: Annotated[str, Field(pattern=r"^[A-Za-z0-9_./-]+$")]
    media_type: str
    digest: Digest
    size_bytes: StrictInt = Field(ge=0)
    artifact_ref: Ref

    @field_validator("filename")
    @classmethod
    def safe_relative_name(cls, value):
        if value.startswith("/") or any(part in {"", ".", ".."} for part in value.split("/")):
            raise ValueError("Artifact filename must be a safe relative path")
        return value


class CompilationResult(DomainRecord):
    input_digest: Digest
    draft_ref: Ref
    draft_revision: StrictInt = Field(ge=1)
    compiler_revision: str
    canonicalization_revision: str
    source_subject_ref: Ref
    sdk_release_ref: Ref
    adopter_ref: Ref
    target_binding_ref: Ref
    read_set_refs: tuple[Ref, ...] = Field(max_length=256)
    selected_capabilities: tuple[str, ...]
    rule_set_digests: dict[str, Digest]
    contract_manifest_digest: Digest
    configuration_digest: Digest | None = None
    reference_digest: Digest
    provenance: tuple[FieldProvenance, ...]
    unresolved_slots: tuple[BindingSlot, ...]
    secret_policy_refs: tuple[Ref, ...]
    artifact_manifest: tuple[CompilationArtifact, ...]
    status: Literal["planning", "blocked", "ready_for_certification"]
    blockers: tuple[CompilationBlocker, ...]
