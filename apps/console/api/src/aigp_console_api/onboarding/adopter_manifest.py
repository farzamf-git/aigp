"""Use-case-neutral schema/consumer manifest supplied by an approved application CI adapter."""

from __future__ import annotations

from typing import Literal

from pydantic import Field, StrictInt, model_validator

from agentic_harness.shared.contracts import ImmutableSchema
from aigp_console_api.control_configuration import OWNER_SCHEMAS
from aigp_console_api.onboarding.contract_models import (
    Digest,
    DomainRecord,
    Ref,
    SchemaDescriptor,
    ValidatorDescriptor,
)
from aigp_console_api.onboarding.schema_inventory import validate_local_schema
from aigp_console_api.onboarding_contracts import ArtifactRef, SourceBinding


class OwnerConsumerMapping(ImmutableSchema):
    owner: str
    owner_schema_ref: Ref
    application_pointer: str | None = None
    consumer_ref: Ref
    validator_ref: Ref
    effect: Literal["metadata", "restart", "new_run", "provider_effect", "recertify"]


class ApplicationSchemaManifest(ImmutableSchema):
    schema_version: Literal["aigp.application-schema-manifest.v1"] = "aigp.application-schema-manifest.v1"
    application_ref: Ref
    scope_ref: Ref
    environment: str = Field(pattern=r"^environment:")
    manifest_ref: Ref
    inventory_revision: StrictInt = Field(ge=1)
    source_subject_ref: Ref
    source_binding: SourceBinding
    sdk_release_ref: Ref
    application_schema: SchemaDescriptor
    schemas: tuple[SchemaDescriptor, ...] = Field(min_length=1, max_length=256)
    validators: tuple[ValidatorDescriptor, ...] = Field(min_length=1, max_length=256)
    owner_mappings: tuple[OwnerConsumerMapping, ...] = Field(min_length=1, max_length=29)
    wiring_template: ArtifactRef
    source_map: ArtifactRef
    source_model_ci_attestation_ref: Ref
    required_gate_refs: tuple[Ref, ...] = Field(min_length=1, max_length=128)
    installed_package_digests: dict[str, Digest]

    @model_validator(mode="after")
    def coherent_inventory(self):
        schema_refs = {schema.schema_ref for schema in self.schemas}
        validator_refs = {validator.validator_ref for validator in self.validators}
        if len(schema_refs) != len(self.schemas) or len(validator_refs) != len(self.validators):
            raise ValueError("Application inventory contains duplicate schema/validator refs")
        if self.source_binding.sdk_release_ref != self.sdk_release_ref:
            raise ValueError("Application source and SDK subject differ")
        schemas = {schema.schema_ref: schema for schema in self.schemas}
        if schemas.get(self.application_schema.schema_ref) != self.application_schema:
            raise ValueError("Application root schema is not in its signed inventory")
        if any(schema.source_subject_ref != self.source_subject_ref for schema in self.schemas):
            raise ValueError("Schema inventory binds another source subject")
        mappings = {}
        for mapping in self.owner_mappings:
            if mapping.owner not in OWNER_SCHEMAS or mapping.owner in mappings:
                raise ValueError("Application mapping contains unknown/duplicate owners")
            if mapping.validator_ref not in validator_refs:
                raise ValueError("Application mapping references an unavailable validator")
            if mapping.application_pointer is not None and (
                not mapping.application_pointer.startswith("/")
                or any(part in {"", ".", ".."} for part in mapping.application_pointer[1:].split("/"))
            ):
                raise ValueError("Application consumer pointer is invalid")
            mappings[mapping.owner] = mapping
        for validator in self.validators:
            if (
                validator.input_schema_ref not in schema_refs
                or validator.output_schema_ref not in schema_refs
                or validator.source_subject_ref != self.source_subject_ref
            ):
                raise ValueError("Validator belongs to another source/schema inventory")
            if (
                schemas[validator.input_schema_ref].schema_digest != validator.input_schema_digest
                or schemas[validator.output_schema_ref].schema_digest != validator.output_schema_digest
            ):
                raise ValueError("Validator schema digests differ from the signed inventory")
        for schema in self.schemas:
            validate_local_schema(schema.schema_definition)
        return self


class SourceInventoryImportPayload(ImmutableSchema):
    schema_manifest: ArtifactRef
    source_model_attestation: ArtifactRef


class ApprovedSourceInventory(DomainRecord):
    manifest_ref: Ref
    manifest_digest: Digest
    source_subject_ref: Ref
    sdk_release_ref: Ref
    source_binding: SourceBinding
    inventory_revision: StrictInt = Field(ge=1)
    schema_manifest: ArtifactRef
    source_model_attestation: ArtifactRef
    # No inline application code or megabyte schema blobs in the journal.
    schema_refs: tuple[Ref, ...] = Field(min_length=1, max_length=256)
    validator_refs: tuple[Ref, ...] = Field(min_length=1, max_length=256)


class SchemaInventoryBinding(DomainRecord):
    schema_ref: Ref
    schema_digest: Digest
    descriptor_digest: Digest
    source_inventory_ref: Ref
