"""Scoped authoring/read/compile routes. Publication uses the common plan engine."""

from __future__ import annotations

from copy import deepcopy
from dataclasses import fields
from hashlib import sha256
from typing import Annotated
from uuid import uuid4

from fastapi import APIRouter, Depends, Header, Query
from pydantic import Field, ValidationError

from agentic_harness.shared.contracts import ImmutableSchema
from aigp_console_api.control_configuration import owner_model, reject_secret_values
from aigp_console_api.onboarding.adopter_manifest import (
    ApplicationSchemaManifest,
    ApprovedSourceInventory,
    SchemaInventoryBinding,
    SourceInventoryImportPayload,
)
from aigp_console_api.onboarding.attestations import verified_application_manifest
from aigp_console_api.onboarding.canonical import content_digest, parse_finite_json
from aigp_console_api.onboarding.compiler import compile_configuration
from aigp_console_api.onboarding.configuration_models import (
    CompilationResult,
    ConfigurationCompilePayload,
    ConfigurationDraft,
    ConfigurationDraftValues,
    OwnerRuleSet,
)
from aigp_console_api.onboarding.contract_catalogue import validate_definition
from aigp_console_api.onboarding.contract_models import (
    ContractDraft,
    ContractDraftValues,
    ContractValidationRecord,
    ContractVersion,
    SchemaDescriptor,
)
from aigp_console_api.onboarding.schema_inventory import (
    compare_schemas,
    installed_owner_inventory,
    validate_local_schema,
)
from aigp_console_api.onboarding.service import actor, header, invalid
from aigp_console_api.onboarding_contracts import (
    ArtifactInventory,
    ArtifactRef,
    MutationEnvelope,
    OnboardingPage,
    changed,
)
from aigp_console_api.onboarding_repository import Write


class ContractValidationPayload(ImmutableSchema):
    consumer_baseline_refs: tuple[str, ...] = ()


class InstalledSchemaInventory(ImmutableSchema):
    schemas: tuple[SchemaDescriptor, ...]


def _compilation_fingerprint(inputs):
    values = {field.name: getattr(inputs, field.name) for field in fields(inputs) if field.name != "wiring_template"}
    template = inputs.wiring_template
    values["wiring_template"] = None if template is None else {
        "template_ref": template.template_ref, "source_subject_ref": template.source_subject_ref,
        "version": template.version, "expected_digest": template.expected_digest,
        "actual_digest": "sha256:" + sha256(template.content).hexdigest(),
    }
    return content_digest(values)


class AuthoringReferenceChoice(ImmutableSchema):
    ref: str
    label: str
    revision: int = Field(ge=1)
    digest: str = Field(pattern=r"^sha256:[0-9a-f]{64}$")


class ParentProfileProjection(AuthoringReferenceChoice):
    owner: str
    schema_ref: str
    # Only the approved non-secret projection; providers never return credentials.
    values: dict


class ConfigurationAuthoringChoices(ImmutableSchema):
    application_ref: str
    environment: str
    scope_ref: str
    adapter_status: str
    installed_owner_schemas: tuple[SchemaDescriptor, ...]
    approved_application_schemas: tuple[SchemaDescriptor, ...] = ()
    rule_sets: tuple[OwnerRuleSet, ...] = ()
    parent_profiles: tuple[ParentProfileProjection, ...] = ()
    target_choices: tuple[AuthoringReferenceChoice, ...] = ()
    source_choices: tuple[AuthoringReferenceChoice, ...] = ()
    required_inputs: tuple[str, ...] = ()


def _domain(binding, principal, domain_action, onboarding_action):
    principal.require(onboarding_action, binding.scope_ref)
    principal.require(domain_action, binding.scope_ref)


def _partial_owner_values(values):
    """Save incomplete valid intent but reject unknown owner fields and credentials."""
    reject_secret_values(values.application_values)
    if set(values.application_values) - set(values.selected_capabilities):
        raise invalid("Configuration contains an unselected owner.")
    for owner, value in values.application_values.items():
        schema = owner_model(owner).model_json_schema()
        if set(value) - set(schema.get("properties", {})):
            raise invalid("Configuration contains undeclared owner fields.")


class ContractConfigurationService:
    def __init__(self, lifecycle, *, configuration_resolver=None, settings_validator=None, schema_resolver=None,
                 authoring_choices_resolver=None, source_verification_resolver=None):
        self.lifecycle = lifecycle
        self.repository = lifecycle.repository
        self.configuration_resolver = configuration_resolver
        self.settings_validator = settings_validator
        self.schema_resolver = schema_resolver
        self.authoring_choices_resolver = authoring_choices_resolver
        self.source_verification_resolver = source_verification_resolver

    def import_source_inventory(self, binding, principal, key, envelope):
        _domain(binding, principal, "contracts:source_inventory", "onboarding:validate")
        previous, _, _ = self.lifecycle._existing(binding.scope_ref, "contracts:source_inventory", principal, key, envelope)
        if previous:
            return self.lifecycle.replay_result(previous, ApprovedSourceInventory)
        self.lifecycle._create(envelope)
        if self.source_verification_resolver is None:
            raise invalid("The trusted source/model verification adapter is unavailable.", "source_verifier_unavailable", 503)
        policy, verifier = self.source_verification_resolver(binding, envelope.payload, principal)
        if (policy.application_ref, policy.environment, policy.scope_ref, policy.source_policy_ref) != (
            binding.application_ref, binding.environment, binding.scope_ref, binding.source_policy_ref
        ):
            raise invalid("Source verification policy differs from the allocated binding.", status=409)
        manifest_bytes = self.repository.get_artifact(binding.scope_ref, envelope.payload.schema_manifest)
        envelope_bytes = self.repository.get_artifact(binding.scope_ref, envelope.payload.source_model_attestation)
        manifest = verified_application_manifest(manifest_bytes, envelope_bytes, expectations=policy, verifier=verifier)
        if len(manifest.schemas) > 98:
            raise invalid("Source inventory exceeds this atomic index protocol's 98-schema limit.")
        # All executable/source-map references must already be verified artifacts
        # in this application scope. This endpoint never uploads/executes code.
        for artifact in (manifest.wiring_template, manifest.source_map, manifest.source_binding.source_artifact):
            self.repository.get_artifact(binding.scope_ref, artifact)
        digest = envelope.payload.schema_manifest.digest
        ref = "source-inventory:" + content_digest({
            "scope": binding.scope_ref, "manifest_ref": manifest.manifest_ref,
            "inventory_revision": manifest.inventory_revision,
        }).removeprefix("sha256:")
        existing = self.repository.get(binding.scope_ref, "source_inventory", ref, ApprovedSourceInventory)
        if existing and existing.manifest_digest != digest:
            raise invalid("The immutable source inventory revision has different content.", status=409)
        record = existing or ApprovedSourceInventory(
            **header(ref, binding.scope_ref, actor(principal)),
            manifest_ref=manifest.manifest_ref, manifest_digest=digest,
            source_subject_ref=manifest.source_subject_ref, sdk_release_ref=manifest.sdk_release_ref,
            source_binding=manifest.source_binding, inventory_revision=manifest.inventory_revision,
            schema_manifest=envelope.payload.schema_manifest, source_model_attestation=envelope.payload.source_model_attestation,
            schema_refs=tuple(item.schema_ref for item in manifest.schemas),
            validator_refs=tuple(item.validator_ref for item in manifest.validators),
        )
        writes = [] if existing else [Write(binding.scope_ref, "source_inventory", ref, record)]
        for schema in manifest.schemas:
            descriptor_digest = content_digest(schema)
            index = self.repository.get(binding.scope_ref, "schema_index", schema.schema_ref, SchemaInventoryBinding)
            if index and index.descriptor_digest != descriptor_digest:
                raise invalid("Schema ref is already bound to another immutable source descriptor.", status=409)
            if index is None:
                index = SchemaInventoryBinding(
                    **header(schema.schema_ref, binding.scope_ref, actor(principal)),
                    schema_ref=schema.schema_ref, schema_digest=schema.schema_digest,
                    descriptor_digest=descriptor_digest, source_inventory_ref=ref,
                )
                writes.append(Write(binding.scope_ref, "schema_index", schema.schema_ref, index))
        return self.lifecycle._commit(
            binding.scope_ref, "contracts:source_inventory", principal, key, envelope,
            tuple(writes),
            "source_inventory", record,
        )

    def source_manifest(self, binding, ref):
        record = self.lifecycle.record(binding, "source_inventory", ref, ApprovedSourceInventory)
        content = self.repository.get_artifact(binding.scope_ref, record.schema_manifest)
        return ApplicationSchemaManifest.model_validate(parse_finite_json(content, maximum_bytes=1024 * 1024))

    def authoring_choices(self, binding, principal):
        _domain(binding, principal, "configuration:read", "onboarding:read")
        installed = installed_owner_inventory(source_subject_ref="source:installed-aigp-sdk")
        if self.authoring_choices_resolver is None:
            return ConfigurationAuthoringChoices(
                application_ref=binding.application_ref, environment=binding.environment,
                scope_ref=binding.scope_ref, adapter_status="application_adapter_unconfigured",
                installed_owner_schemas=installed,
                required_inputs=("approved_source_model_attestation", "published_owner_rules",
                                 "current_parent_profiles", "approved_target_binding",
                                 "application_settings_validator", "approved_wiring_template"),
            )
        choices = ConfigurationAuthoringChoices.model_validate(self.authoring_choices_resolver(binding, principal))
        if (choices.application_ref, choices.environment, choices.scope_ref) != (
            binding.application_ref, binding.environment, binding.scope_ref
        ) or choices.installed_owner_schemas != installed:
            raise invalid("Authoring choices differ from the allocated scope and installed SDK.", status=409)
        for profile in choices.parent_profiles:
            reject_secret_values(profile.values)
        return choices

    def schema(self, binding, ref):
        if self.schema_resolver is not None:
            descriptor = self.schema_resolver(binding, ref)
        else:
            descriptor = self.repository.get(binding.scope_ref, "schema_inventory", ref, SchemaDescriptor)
            if descriptor is None:
                index = self.repository.get(binding.scope_ref, "schema_index", ref, SchemaInventoryBinding)
                if index:
                    descriptor = next(
                        (schema for schema in self.source_manifest(binding, index.source_inventory_ref).schemas
                         if schema.schema_ref == ref and content_digest(schema) == index.descriptor_digest), None
                    )
        if descriptor is None or descriptor.schema_ref != ref:
            raise invalid("Schema is unavailable in the approved inventory.", "schema_unavailable", 409)
        return descriptor

    def save_draft(self, binding, principal, key, envelope, *, kind, ref=None):
        contract = kind == "contract_draft"
        domain_action = "contracts:draft" if contract else "configuration:draft"
        model = ContractDraft if contract else ConfigurationDraft
        _domain(binding, principal, domain_action, "onboarding:draft")
        old_command, _, _ = self.lifecycle._existing(binding.scope_ref, domain_action, principal, key, envelope)
        if old_command:
            return self.lifecycle.replay_result(old_command, model)
        if contract:
            reject_secret_values(envelope.payload.definition)
            for schema_ref in (envelope.payload.input_schema_ref, envelope.payload.output_schema_ref):
                self.schema(binding, schema_ref)
        else:
            _partial_owner_values(envelope.payload)
        if ref is None:
            self.lifecycle._create(envelope)
            ref = f"draft:{uuid4()}"
            record = model(**header(ref, binding.scope_ref, actor(principal)), values=envelope.payload)
            write = Write(binding.scope_ref, kind, ref, record)
        else:
            old = self.lifecycle.record(binding, kind, ref, model)
            self.lifecycle._expected(envelope, old)
            record = changed(old, actor(principal), values=envelope.payload)
            write = Write(binding.scope_ref, kind, ref, record, old.revision)
        return self.lifecycle._commit(
            binding.scope_ref, domain_action, principal, key, envelope, (write,), kind, record
        )

    def validate_contract(self, binding, principal, key, envelope):
        _domain(binding, principal, "contracts:draft", "onboarding:validate")
        old_command, _, _ = self.lifecycle._existing(binding.scope_ref, "contracts:validate", principal, key, envelope)
        if old_command:
            return self.lifecycle.replay_result(old_command, ContractValidationRecord)
        draft = self.lifecycle.record(binding, "contract_draft", envelope.subject_ref, ContractDraft)
        self.lifecycle._expected(envelope, draft)
        input_schema = self.schema(binding, draft.values.input_schema_ref)
        output_schema = self.schema(binding, draft.values.output_schema_ref)
        validate_definition(draft.values, input_schema, output_schema)
        validate_local_schema(input_schema.schema_definition)
        validate_local_schema(output_schema.schema_definition)
        reports = []
        for baseline_ref in envelope.payload.consumer_baseline_refs:
            baseline = self.lifecycle.record(binding, "contract_version", baseline_ref, ContractVersion)
            baseline_input = self.schema(binding, baseline.input_schema_ref)
            baseline_output = self.schema(binding, baseline.output_schema_ref)
            reports.append(compare_schemas(baseline_input.schema_definition, input_schema.schema_definition, direction="input"))
            reports.append(compare_schemas(baseline_output.schema_definition, output_schema.schema_definition, direction="output"))
        # Validator/source attestations remain required by publication planning.
        result = ContractValidationRecord(
            **header(f"validation:{uuid4()}", binding.scope_ref, actor(principal)),
            draft_ref=draft.ref, draft_revision=draft.revision,
            input_schema_digest=input_schema.schema_digest, output_schema_digest=output_schema.schema_digest,
            consumer_baseline_refs=envelope.payload.consumer_baseline_refs,
            compatibility=tuple(reports),
        )
        return self.lifecycle._commit(
            binding.scope_ref, "contracts:validate", principal, key, envelope,
            (
                Write(binding.scope_ref, "contract_draft", draft.ref, draft, draft.revision),
                Write(binding.scope_ref, "contract_validation", result.ref, result),
            ), "contract_validation", result,
        )

    def compile(self, binding, principal, key, envelope):
        _domain(binding, principal, "configuration:compile", "onboarding:validate")
        old_command, _, _ = self.lifecycle._existing(binding.scope_ref, "configuration:compile", principal, key, envelope)
        if old_command:
            return self.lifecycle.replay_result(old_command, CompilationResult)
        draft = self.lifecycle.record(binding, "configuration_draft", envelope.subject_ref, ConfigurationDraft)
        self.lifecycle._expected(envelope, draft)
        if envelope.payload.target_binding_ref != draft.values.target_binding_ref:
            raise invalid("Compilation target differs from the draft.", "target_conflict", 409)
        if self.configuration_resolver is None:
            raise invalid("The approved application compilation resolver is unavailable.", status=503)
        # Detach before compilation: frozen dataclasses do not freeze nested
        # dicts. A live resolver mapping must not mutate both "old" and fresh
        # comparisons or alter the generated artifact during compilation.
        inputs = deepcopy(self.configuration_resolver(binding, draft, envelope.payload, principal))
        original_fingerprint = _compilation_fingerprint(inputs)
        if (
            inputs.draft != draft or inputs.read_set_refs != envelope.payload.parent_read_set_refs
            or inputs.application_ref != binding.application_ref or inputs.environment != binding.environment
            or inputs.source_subject_ref != envelope.payload.source_subject_ref
            or inputs.actor_ref != actor(principal)
        ):
            raise invalid("Resolved compilation inputs differ from the exact reviewed draft.", status=409)
        output = compile_configuration(inputs, settings_validator=self.settings_validator)
        # Artifact inserts are immutable; an interrupted record transaction can
        # leave an unreachable artifact but cannot expose a ready compilation.
        artifact_writes = []
        for item in output.result.artifact_manifest:
            artifact = ArtifactRef(
                artifact_ref=item.artifact_ref, digest=item.digest, media_type=item.media_type,
                size_bytes=item.size_bytes, schema_ref="schema:generated-artifact@v1",
                publisher_ref=actor(principal),
            )
            self.repository.put_artifact(binding.scope_ref, artifact, output.artifacts[item.filename])
            inventory = self.repository.get(binding.scope_ref, "artifact", artifact.artifact_ref, ArtifactInventory)
            if inventory is None:
                inventory = ArtifactInventory(
                    **header(artifact.artifact_ref, binding.scope_ref, actor(principal)), artifact=artifact,
                    required_read_actions=("configuration:read",),
                )
                artifact_writes.append(Write(binding.scope_ref, "artifact", artifact.artifact_ref, inventory))
            elif (
                inventory.artifact.digest != artifact.digest
                or inventory.artifact.size_bytes != artifact.size_bytes
                or inventory.required_read_actions != ("configuration:read",)
            ):
                raise invalid("Generated artifact inventory conflicts with its immutable content.", status=409)
        # Re-resolve current parents/source immediately before conditional commit.
        fresh = deepcopy(self.configuration_resolver(binding, draft, envelope.payload, principal))
        if _compilation_fingerprint(fresh) != original_fingerprint:
            raise invalid("Compilation read set changed.", "compilation_read_set_conflict", 409)
        current = self.repository.get(binding.scope_ref, "configuration_draft", draft.ref, ConfigurationDraft)
        if current is None or current.revision != draft.revision:
            raise invalid("Configuration draft changed during compilation.", status=409)
        existing = self.repository.get(binding.scope_ref, "compilation", output.result.ref, CompilationResult)
        if existing:
            if existing.input_digest != output.result.input_digest:
                raise invalid("Immutable compilation identity conflicts.", status=409)
            result, writes = existing, ()
        else:
            result = output.result
            writes = (Write(binding.scope_ref, "compilation", result.ref, result),)
        return self.lifecycle._commit(
            binding.scope_ref, "configuration:compile", principal, key, envelope,
            (*writes, *artifact_writes, Write(binding.scope_ref, "configuration_draft", draft.ref, draft, draft.revision)),
            "compilation", result,
        )


def register_contract_config_routes(app, service, authenticate):
    domain = getattr(service, "contract_configuration_service", None)
    if domain is None:
        domain = ContractConfigurationService(service)
        service.contract_configuration_service = domain
    router = APIRouter(prefix="/v1/onboarding/applications/{application_ref}/environments/{environment}")
    principal_dep = Depends(authenticate)

    def binding(application_ref, environment, principal):
        return service.resolve_scope(application_ref, environment, principal)

    def checked(call):
        try:
            return call()
        except (ValueError, ValidationError) as error:
            raise invalid("The domain input violates its approved schema or inheritance rules.") from error

    @router.get("/schema-inventory", response_model=InstalledSchemaInventory)
    def schema_inventory(application_ref: str, environment: str, principal=principal_dep):
        bound = binding(application_ref, environment, principal)
        _domain(bound, principal, "contracts:read", "onboarding:read")
        return {"schemas": installed_owner_inventory(source_subject_ref="source:installed-aigp-sdk")}

    @router.post("/source-model-inventories", response_model=ApprovedSourceInventory, status_code=201)
    def import_source_inventory(application_ref: str, environment: str,
                                request: MutationEnvelope[SourceInventoryImportPayload],
                                key: Annotated[str, Header(alias="Idempotency-Key")], principal=principal_dep):
        bound = binding(application_ref, environment, principal)
        return checked(lambda: domain.import_source_inventory(bound, principal, key, request))

    @router.get("/source-model-inventories", response_model=OnboardingPage[ApprovedSourceInventory])
    def source_inventories(application_ref: str, environment: str, limit: int = Query(default=25, ge=1, le=100),
                           cursor: str | None = None, principal=principal_dep):
        bound = binding(application_ref, environment, principal)
        _domain(bound, principal, "contracts:read", "onboarding:read")
        return service.page(principal, bound.scope_ref, "source_inventory", ApprovedSourceInventory, limit=limit, cursor=cursor)

    @router.get("/source-model-inventories/{inventory_ref}", response_model=ApplicationSchemaManifest)
    def source_inventory(application_ref: str, environment: str, inventory_ref: str, principal=principal_dep):
        bound = binding(application_ref, environment, principal)
        _domain(bound, principal, "contracts:read", "onboarding:read")
        return checked(lambda: domain.source_manifest(bound, inventory_ref))

    @router.get("/configuration/authoring-choices", response_model=ConfigurationAuthoringChoices)
    def authoring_choices(application_ref: str, environment: str, principal=principal_dep):
        bound = binding(application_ref, environment, principal)
        return checked(lambda: domain.authoring_choices(bound, principal))

    @router.get("/contract-drafts", response_model=OnboardingPage[ContractDraft])
    def contract_drafts(application_ref: str, environment: str, limit: int = Query(default=25, ge=1, le=100),
                        cursor: str | None = None, principal=principal_dep):
        bound = binding(application_ref, environment, principal)
        _domain(bound, principal, "contracts:read", "onboarding:read")
        return service.page(principal, bound.scope_ref, "contract_draft", ContractDraft, limit=limit, cursor=cursor)

    @router.get("/contract-drafts/{draft_ref}", response_model=ContractDraft)
    def get_contract_draft(application_ref: str, environment: str, draft_ref: str, principal=principal_dep):
        bound = binding(application_ref, environment, principal)
        _domain(bound, principal, "contracts:read", "onboarding:read")
        return service.record(bound, "contract_draft", draft_ref, ContractDraft)

    @router.get("/configuration-drafts", response_model=OnboardingPage[ConfigurationDraft])
    def configuration_drafts(application_ref: str, environment: str, limit: int = Query(default=25, ge=1, le=100),
                             cursor: str | None = None, principal=principal_dep):
        bound = binding(application_ref, environment, principal)
        _domain(bound, principal, "configuration:read", "onboarding:read")
        return service.page(principal, bound.scope_ref, "configuration_draft", ConfigurationDraft, limit=limit, cursor=cursor)

    @router.get("/configuration-drafts/{draft_ref}", response_model=ConfigurationDraft)
    def get_configuration_draft(application_ref: str, environment: str, draft_ref: str, principal=principal_dep):
        bound = binding(application_ref, environment, principal)
        _domain(bound, principal, "configuration:read", "onboarding:read")
        return service.record(bound, "configuration_draft", draft_ref, ConfigurationDraft)

    @router.post("/contract-drafts", response_model=ContractDraft, status_code=201)
    def create_contract(application_ref: str, environment: str, request: MutationEnvelope[ContractDraftValues],
                        key: Annotated[str, Header(alias="Idempotency-Key")], principal=principal_dep):
        bound = binding(application_ref, environment, principal)
        return checked(lambda: domain.save_draft(bound, principal, key, request, kind="contract_draft"))

    @router.put("/contract-drafts/{draft_ref}", response_model=ContractDraft)
    def update_contract(application_ref: str, environment: str, draft_ref: str,
                        request: MutationEnvelope[ContractDraftValues],
                        key: Annotated[str, Header(alias="Idempotency-Key")], principal=principal_dep):
        bound = binding(application_ref, environment, principal)
        return checked(lambda: domain.save_draft(bound, principal, key, request, kind="contract_draft", ref=draft_ref))

    @router.post("/contract-drafts/{draft_ref}/validate", response_model=ContractValidationRecord)
    def validate_contract(application_ref: str, environment: str, draft_ref: str,
                          request: MutationEnvelope[ContractValidationPayload],
                          key: Annotated[str, Header(alias="Idempotency-Key")], principal=principal_dep):
        if request.subject_ref != draft_ref:
            raise invalid("Validation subject differs from the path.", status=409)
        bound = binding(application_ref, environment, principal)
        return checked(lambda: domain.validate_contract(bound, principal, key, request))

    @router.get("/contract-versions/{contract_ref}", response_model=ContractVersion)
    def get_contract(application_ref: str, environment: str, contract_ref: str, principal=principal_dep):
        bound = binding(application_ref, environment, principal)
        _domain(bound, principal, "contracts:read", "onboarding:read")
        return service.record(bound, "contract_version", contract_ref, ContractVersion)

    @router.post("/configuration-drafts", response_model=ConfigurationDraft, status_code=201)
    def create_configuration(application_ref: str, environment: str, request: MutationEnvelope[ConfigurationDraftValues],
                             key: Annotated[str, Header(alias="Idempotency-Key")], principal=principal_dep):
        bound = binding(application_ref, environment, principal)
        return checked(lambda: domain.save_draft(bound, principal, key, request, kind="configuration_draft"))

    @router.put("/configuration-drafts/{draft_ref}", response_model=ConfigurationDraft)
    def update_configuration(application_ref: str, environment: str, draft_ref: str,
                             request: MutationEnvelope[ConfigurationDraftValues],
                             key: Annotated[str, Header(alias="Idempotency-Key")], principal=principal_dep):
        bound = binding(application_ref, environment, principal)
        return checked(lambda: domain.save_draft(bound, principal, key, request, kind="configuration_draft", ref=draft_ref))

    @router.post("/configuration-drafts/{draft_ref}/compile", response_model=CompilationResult)
    def compile_configuration_route(application_ref: str, environment: str, draft_ref: str,
                                    request: MutationEnvelope[ConfigurationCompilePayload],
                                    key: Annotated[str, Header(alias="Idempotency-Key")], principal=principal_dep):
        if request.subject_ref != draft_ref:
            raise invalid("Compilation subject differs from the path.", status=409)
        bound = binding(application_ref, environment, principal)
        return checked(lambda: domain.compile(bound, principal, key, request))

    @router.get("/configuration-compilations/{compilation_ref}", response_model=CompilationResult)
    def get_compilation(application_ref: str, environment: str, compilation_ref: str, principal=principal_dep):
        bound = binding(application_ref, environment, principal)
        _domain(bound, principal, "configuration:read", "onboarding:read")
        return service.record(bound, "compilation", compilation_ref, CompilationResult)

    app.include_router(router)
    return domain
