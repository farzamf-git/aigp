"""Scoped immutable contract versions and CAS metadata. Called only by approved effects."""

from __future__ import annotations

from datetime import UTC, datetime

from aigp_console_api.onboarding.canonical import content_digest
from aigp_console_api.onboarding.contract_models import (
    ContractAlias,
    ContractDraftValues,
    ContractLifecycle,
    ContractVersion,
    SchemaDescriptor,
    ValidatorDescriptor,
)


class CatalogueConflict(ValueError):
    pass


def validate_definition(values, input_schema, output_schema):
    """Use installed SDK contracts rather than publishing arbitrary metadata."""
    from aigp_console_api.onboarding.schema_inventory import validate_local_schema

    validate_local_schema(input_schema.schema_definition)
    validate_local_schema(output_schema.schema_definition)
    if input_schema.schema_mode != "validation" or output_schema.schema_mode != "serialization":
        raise ValueError("Boundary schemas require input validation and output serialization modes")
    if values.family == "interface":
        from agentic_harness.shared.contracts.interfaces.definitions import InterfaceContract

        definition = InterfaceContract.model_validate(values.definition)
        if definition.contract_id != values.contract_id or definition.version != values.version:
            raise ValueError("Interface definition ID/version differ from the publication")
        for actual, approved in (
            (definition.input_schema, input_schema.schema_definition),
            (definition.output_schema, output_schema.schema_definition),
        ):
            if content_digest(actual) != content_digest(approved):
                raise ValueError("Interface schemas differ from their approved inventory")
            if actual.get("type") != "object" or actual.get("additionalProperties") is not False:
                raise ValueError("Interface payload models must reject unknown top-level fields")
    else:
        from agentic_harness.shared.contracts.components.definitions import (
            ComponentContract,
            ContractKind,
        )

        definition = ComponentContract.model_validate(values.definition)
        if (
            definition.name != values.contract_id or definition.version != values.version
            or definition.kind != ContractKind.AGENT_TO_AGENT
            or definition.input_schema_ref != input_schema.schema_ref
            or definition.output_schema_ref != output_schema.schema_ref
        ):
            raise ValueError("Component boundary definition differs from its approved handoff")
    return definition.model_dump(mode="json")


class ContractCatalogue:
    def __init__(self, repository):
        self.repository = repository

    def version_ref(self, scope_ref, contract_id, version):
        return "contract:" + content_digest({
            "scope_ref": scope_ref, "contract_id": contract_id, "version": version,
        }).removeprefix("sha256:")

    def publish(
        self, *, scope_ref, principal, values: ContractDraftValues,
        schemas: dict[str, SchemaDescriptor], validators: dict[str, ValidatorDescriptor],
        source_subject_ref, sdk_release_ref, adopter_ref, compiler_revision,
        ci_attestation_refs, operation_ref, expected_content_digest=None,
    ):
        principal.require("contracts:publish", scope_ref)
        principal.require("onboarding:apply", scope_ref)
        # Trusted inventory descriptors must be supplied by the operation's
        # approved source/model-attestation resolver, never from browser data.
        if values.family == "interface" and not (
            values.version.startswith("v") and values.version[1:].isdigit()
            and int(values.version[1:]) > 0
        ):
            raise ValueError("Interface contracts require a positive vN version")
        try:
            input_schema = schemas[values.input_schema_ref]
            output_schema = schemas[values.output_schema_ref]
            selected_validators = tuple(validators[ref] for ref in values.validator_refs)
        except KeyError as error:
            raise ValueError("Contract references an unapproved schema or validator") from error
        definition = validate_definition(values, input_schema, output_schema)
        if any(
            validator.input_schema_ref != input_schema.schema_ref
            or validator.output_schema_ref != output_schema.schema_ref
            or validator.input_schema_digest != input_schema.schema_digest
            or validator.output_schema_digest != output_schema.schema_digest
            or validator.source_subject_ref != source_subject_ref
            for validator in selected_validators
        ):
            raise ValueError("Validator source and boundary schemas differ from publication")
        if any(schema.source_subject_ref != source_subject_ref for schema in (input_schema, output_schema)):
            raise ValueError("Schema source differs from approved publication")
        content = {
            "family": values.family, "contract_id": values.contract_id, "version": values.version,
            "definition": definition, "input_schema_ref": input_schema.schema_ref,
            "input_schema_digest": input_schema.schema_digest,
            "output_schema_ref": output_schema.schema_ref,
            "output_schema_digest": output_schema.schema_digest,
            "validator_refs": values.validator_refs,
            "validator_digest": content_digest(tuple(v.validator_digest for v in selected_validators)),
            "source_subject_ref": source_subject_ref, "sdk_release_ref": sdk_release_ref,
            "adopter_ref": adopter_ref, "compiler_revision": compiler_revision,
            "ci_attestation_refs": tuple(ci_attestation_refs), "consumer_refs": values.consumer_refs,
        }
        digest = content_digest(content)
        if expected_content_digest is not None and digest != expected_content_digest:
            raise CatalogueConflict("Publication differs from the exact approved postcondition")
        ref = self.version_ref(scope_ref, values.contract_id, values.version)
        existing = self.repository.get(scope_ref, "contract_version", ref, ContractVersion)
        if existing is not None:
            if existing.content_digest != digest:
                raise CatalogueConflict("Contract ID/version already binds different immutable content")
            return existing
        now = datetime.now(UTC)
        actor = "principal:" + principal.identity.subject_key
        record = ContractVersion(
            ref=ref, scope_ref=scope_ref, revision=1, created_at=now, updated_at=now,
            created_by_ref=actor, updated_by_ref=actor, content_digest=digest, **content,
        )
        try:
            self.repository.insert(scope_ref, "contract_version", ref, record)
        except Exception:
            raced = self.repository.get(scope_ref, "contract_version", ref, ContractVersion)
            if raced is None or raced.content_digest != digest:
                raise
            return raced
        return record

    def update_alias(self, *, scope_ref, principal, alias, destination_ref, expected_revision, operation_ref):
        principal.require("contracts:alias", scope_ref)
        principal.require("onboarding:apply", scope_ref)
        version = self.repository.get(scope_ref, "contract_version", destination_ref, ContractVersion)
        if version is None:
            raise ValueError("Alias destination is not an approved scoped version")
        ref = "contract-alias:" + content_digest({"scope": scope_ref, "alias": alias}).removeprefix("sha256:")
        old = self.repository.get(scope_ref, "contract_alias", ref, ContractAlias)
        if (old.revision if old else 0) != expected_revision:
            raise CatalogueConflict("Alias revision changed")
        now = datetime.now(UTC)
        actor = "principal:" + principal.identity.subject_key
        record = ContractAlias(
            ref=ref, scope_ref=scope_ref, revision=expected_revision + 1,
            created_at=old.created_at if old else now, updated_at=now,
            created_by_ref=old.created_by_ref if old else actor, updated_by_ref=actor,
            alias=alias, destination_ref=destination_ref, destination_digest=version.content_digest,
            operation_ref=operation_ref,
        )
        if old:
            self.repository.replace(scope_ref, "contract_alias", ref, record, expected_revision)
        else:
            self.repository.insert(scope_ref, "contract_alias", ref, record)
        return record

    def change_lifecycle(
        self, *, scope_ref, principal, contract_ref, state, expected_revision,
        operation_ref, dependency_refs, replacement_ref=None, reason_code=None,
    ):
        principal.require("contracts:lifecycle", scope_ref)
        principal.require("onboarding:apply", scope_ref)
        if state == "withdrawn" and dependency_refs:
            raise CatalogueConflict("Retained consumer/run dependencies block withdrawal")
        version = self.repository.get(scope_ref, "contract_version", contract_ref, ContractVersion)
        if version is None:
            raise ValueError("Lifecycle subject is not an approved scoped version")
        ref = "contract-lifecycle:" + content_digest({"contract": contract_ref}).removeprefix("sha256:")
        old = self.repository.get(scope_ref, "contract_lifecycle", ref, ContractLifecycle)
        if (old.revision if old else 0) != expected_revision:
            raise CatalogueConflict("Contract lifecycle revision changed")
        if old and old.state == "withdrawn" and state != "withdrawn":
            raise CatalogueConflict("Withdrawn contract cannot be silently republished")
        if replacement_ref is not None and self.repository.get(scope_ref, "contract_version", replacement_ref, ContractVersion) is None:
            raise ValueError("Replacement is not a scoped contract version")
        now = datetime.now(UTC)
        actor = "principal:" + principal.identity.subject_key
        record = ContractLifecycle(
            ref=ref, scope_ref=scope_ref, revision=expected_revision + 1,
            created_at=old.created_at if old else now, updated_at=now,
            created_by_ref=old.created_by_ref if old else actor, updated_by_ref=actor,
            contract_ref=contract_ref, contract_digest=version.content_digest,
            state=state, replacement_ref=replacement_ref, reason_code=reason_code,
            operation_ref=operation_ref,
        )
        if old:
            self.repository.replace(scope_ref, "contract_lifecycle", ref, record, expected_revision)
        else:
            self.repository.insert(scope_ref, "contract_lifecycle", ref, record)
        return record
