"""Closed publication and schema-inventory contracts; never executable import requests."""

from __future__ import annotations

from typing import Annotated, Literal

from pydantic import Field, StrictInt, field_validator, model_validator

from agentic_harness.shared.contracts import ImmutableSchema
from aigp_console_api.onboarding_contracts import ModelHeader

Digest = Annotated[str, Field(pattern=r"^sha256:[0-9a-f]{64}$")]
Ref = Annotated[str, Field(min_length=3, max_length=512)]


class SchemaDescriptor(ImmutableSchema):
    schema_ref: Ref
    owner: str
    distribution: str
    version: str
    schema_name: str
    schema_digest: Digest
    source_subject_ref: Ref
    source_path: str
    schema_artifact_ref: Ref
    schema_definition: dict = Field(max_length=1024)
    schema_mode: Literal["validation", "serialization", "configuration"]
    supported_features: tuple[str, ...] = ()
    field_classifications: dict[str, Literal["public", "sensitive", "secret_reference"]] = {}
    inventory_revision: StrictInt = Field(ge=1)

    @model_validator(mode="after")
    def exact_schema_digest(self):
        from aigp_console_api.onboarding.canonical import content_digest

        if content_digest(self.schema_definition) != self.schema_digest:
            raise ValueError("Schema descriptor digest differs from its canonical schema")
        return self


class ValidatorDescriptor(ImmutableSchema):
    validator_ref: Ref
    inventory_revision: StrictInt = Field(ge=1)
    input_schema_ref: Ref
    input_schema_digest: Digest
    output_schema_ref: Ref
    output_schema_digest: Digest
    validator_digest: Digest
    source_subject_ref: Ref
    package_digest: Digest
    lock_digest: Digest
    boundary_kinds: tuple[str, ...]
    adapter_ref: Ref
    runtime_validation_mode: Literal["model", "bound_interface", "bound_agent", "phase"]
    ci_attestation_refs: tuple[Ref, ...] = Field(min_length=1, max_length=32)


class ContractDraftValues(ImmutableSchema):
    family: Literal["interface", "agent_handoff", "phase_boundary"]
    contract_id: Annotated[str, Field(min_length=1, max_length=256)]
    version: Annotated[str, Field(min_length=1, max_length=128)]
    definition: dict
    input_schema_ref: Ref
    output_schema_ref: Ref
    validator_refs: tuple[Ref, ...] = Field(min_length=1, max_length=32)
    consumer_refs: tuple[Ref, ...] = Field(max_length=128)
    sensitivity_classifications: dict[str, str] = {}
    synthetic_examples: tuple[dict, ...] = Field(default=(), max_length=8)
    baseline_refs: tuple[Ref, ...] = Field(default=(), max_length=128)

    @field_validator("version")
    @classmethod
    def safe_version(cls, value):
        if any(char in value for char in "/\\\x00"):
            raise ValueError("Contract versions cannot contain path characters")
        return value


class DomainRecord(ModelHeader):
    """Reuse the common lifecycle's exact revision/time contract."""


class ContractDraft(DomainRecord):
    values: ContractDraftValues


class ContractVersion(DomainRecord):
    family: Literal["interface", "agent_handoff", "phase_boundary"]
    contract_id: str
    version: str
    definition: dict
    input_schema_ref: Ref
    input_schema_digest: Digest
    output_schema_ref: Ref
    output_schema_digest: Digest
    validator_refs: tuple[Ref, ...]
    validator_digest: Digest
    content_digest: Digest
    source_subject_ref: Ref
    sdk_release_ref: Ref
    adopter_ref: Ref
    compiler_revision: str
    ci_attestation_refs: tuple[Ref, ...] = Field(min_length=1)
    consumer_refs: tuple[Ref, ...]


class ContractAlias(DomainRecord):
    alias: Annotated[str, Field(min_length=1, max_length=256, pattern=r"^[A-Za-z0-9._-]+$")]
    destination_ref: Ref
    destination_digest: Digest
    operation_ref: Ref


class ContractLifecycle(DomainRecord):
    contract_ref: Ref
    contract_digest: Digest
    state: Literal["published", "deprecated", "withdrawn"]
    replacement_ref: Ref | None = None
    reason_code: str | None = None
    operation_ref: Ref
    evidence_refs: tuple[Ref, ...] = ()


class CompatibilityIssue(ImmutableSchema):
    path: str
    reason_code: str
    disposition: Literal["breaking", "unsupported"]


class CompatibilityReport(ImmutableSchema):
    comparator_version: Literal["aigp-schema-compatibility-v1"] = "aigp-schema-compatibility-v1"
    old_digest: Digest
    new_digest: Digest
    direction: Literal["input", "output"]
    status: Literal["compatible", "breaking", "unsupported"]
    issues: tuple[CompatibilityIssue, ...]


class ContractValidationRecord(DomainRecord):
    draft_ref: Ref
    draft_revision: StrictInt = Field(ge=1)
    input_schema_digest: Digest
    output_schema_digest: Digest
    consumer_baseline_refs: tuple[Ref, ...]
    compatibility: tuple[CompatibilityReport, ...]
    schema_valid: Literal[True] = True
    publication_ready: Literal[False] = False
    next_requirement: Literal["source-model-attestation-and-reviewed-publication-plan"] = "source-model-attestation-and-reviewed-publication-plan"
