"""Semantic owner boundaries, publication races and safe generated artifacts."""

from concurrent.futures import ThreadPoolExecutor
from types import SimpleNamespace

import pytest
from fastapi import HTTPException

from aigp_console_api.onboarding.canonical import canonical_bytes, content_digest, parse_finite_json
from aigp_console_api.onboarding.configuration_models import FieldRule, OwnerRuleSet
from aigp_console_api.onboarding.contract_catalogue import CatalogueConflict, ContractCatalogue
from aigp_console_api.onboarding.contract_models import (
    ContractDraftValues,
    ContractVersion,
    SchemaDescriptor,
    ValidatorDescriptor,
)
from aigp_console_api.onboarding.generated_artifacts import (
    ApprovedWiringTemplate,
    generate_artifacts,
)
from aigp_console_api.onboarding.inheritance import resolve_owner
from aigp_console_api.onboarding.schema_inventory import (
    compare_schemas,
    installed_owner_inventory,
    validate_local_schema,
)
from aigp_console_api.onboarding_repository import MemoryOnboardingRepository

DIGEST = "sha256:" + "1" * 64
SCOPE = "scope:app-development"


class Principal:
    identity = SimpleNamespace(subject_key="builder")

    def __init__(self, actions=("*",), scopes=(SCOPE,)):
        self.actions, self.scopes = set(actions), set(scopes)

    def require(self, action, scope):
        if ("*" not in self.actions and action not in self.actions) or scope not in self.scopes:
            raise HTTPException(403, "denied")
        return "authorization:test"


def rule(operation, *, pointer="/value", **kwargs):
    return OwnerRuleSet(
        capability="gateway", owner_schema_ref="schema:gateway@1", adopter_schema_ref="schema:app@1",
        revision=1, publication_digest=DIGEST,
        rules=(FieldRule(pointer=pointer, operation=operation, effect="recertify", **kwargs),),
    )


def test_fixed_inventory_exports_all_actual_owner_schemas():
    inventory = installed_owner_inventory(source_subject_ref="source:installed")
    assert len(inventory) == 29
    assert {item.owner for item in inventory} >= {"identity", "gateway", "registry", "contracts", "durable", "iam"}
    assert all(item.schema_digest == content_digest(item.schema_definition) for item in inventory)
    assert next(item for item in inventory if item.owner == "identity").schema_name == "BaseOidcAuthConfig"
    assert next(item for item in inventory if item.owner == "iam").schema_name == "RoleSpec"


@pytest.mark.parametrize("content", [b'{"a":1,"a":2}', b'{"a":NaN}', b'{"a":Infinity}'])
def test_finite_parser_rejects_duplicate_and_nonfinite_values(content):
    with pytest.raises(ValueError):
        parse_finite_json(content)


def test_canonical_preserves_order_and_normalizes_real_sets():
    assert canonical_bytes({"a": frozenset({"b", "a"})}) == b'{"a":["a","b"]}'
    assert canonical_bytes({"a": ["b", "a"]}) != canonical_bytes({"a": ["a", "b"]})
    with pytest.raises(ValueError):
        parse_finite_json(b'{"a":{"b":1}}', maximum_depth=1)


@pytest.mark.parametrize("schema", [
    {"$ref": "https://example.invalid/schema"},
    {"$ref": "file:///tmp/schema"},
    {"$defs": {"x": {"$ref": "#/$defs/x"}}, "$ref": "#/$defs/x"},
    {"$ref": "#/$defs/missing"},
])
def test_schema_refs_never_fetch_or_import(schema):
    with pytest.raises(ValueError):
        validate_local_schema(schema)


def test_compatibility_direction_nested_bounds_and_optional_to_required():
    old = {"type": "object", "properties": {"score": {"type": "integer", "maximum": 850}}, "additionalProperties": False}
    required = {**old, "required": ["score"]}
    assert compare_schemas(old, required, direction="input").status == "breaking"
    widened_output = {"type": "object", "properties": {"score": {"type": "integer", "maximum": 900}}, "additionalProperties": False}
    assert compare_schemas(old, widened_output, direction="output").status == "breaking"
    assert compare_schemas(old, widened_output, direction="input").status == "compatible"
    changed_union = {"anyOf": [{"type": "string"}, {"type": "integer"}]}
    assert compare_schemas({"type": "string"}, changed_union, direction="input").status == "unsupported"
    assert compare_schemas({"type": "string"}, {"type": "string", "x-custom-validator": "new"}, direction="input").status == "unsupported"


@pytest.mark.parametrize("operation,parent,child", [
    ("locked", {"value": "approved"}, {"value": "external"}),
    ("allowed_subset", {"value": ["a"]}, {"value": ["b"]}),
    ("maximum", {"value": 100}, {"value": 101}),
    ("minimum", {"value": 100}, {"value": 99}),
    ("require_true", {"value": True}, {"value": False}),
    ("require_true", {"value": True}, {"value": "true"}),
    ("locked", {"value": "approved"}, {"value": None}),
    ("owner_proof", {"value": {"deny": True}}, {"value": {"allow": True}}),
])
def test_inheritance_cannot_weaken_or_coerce(operation, parent, child):
    with pytest.raises(ValueError):
        resolve_owner("gateway", parent, child, rule(operation))
    assert parent.get("value") is not None


def test_omission_required_union_strength_retention_and_unreviewed_fields():
    result, evidence = resolve_owner("gateway", {"value": ["mandatory"]}, {}, rule("required_union"))
    assert result == {"value": ["mandatory"]} and evidence[0].inherited
    result, _ = resolve_owner("gateway", {"value": ["mandatory"]}, {"value": []}, rule("required_union"))
    assert result == {"value": ["mandatory"]}
    result, _ = resolve_owner("gateway", {"value": "observe"}, {"value": "enforce"},
                              rule("strength", strength_order=("disabled", "observe", "enforce")))
    assert result["value"] == "enforce"
    with pytest.raises(ValueError):
        resolve_owner("gateway", {"value": 7}, {"value": 2}, rule("retention", minimum=7, maximum=30))
    with pytest.raises(ValueError):
        resolve_owner("gateway", {"value": 7}, {"other": 2}, rule("retention", minimum=7, maximum=30))


def publication(repository=None):
    repository = repository or MemoryOnboardingRepository()
    catalogue = ContractCatalogue(repository)
    schemas = {}
    payload_schema = {"type": "object", "additionalProperties": False}
    for name in ("input", "output"):
        schemas[f"schema:{name}"] = SchemaDescriptor(
            schema_ref=f"schema:{name}", owner="contracts", distribution="sample-application", version="1",
            schema_name=name, schema_digest=content_digest(payload_schema), source_subject_ref="source:app",
            source_path="app/models.py", schema_artifact_ref=f"artifact:{name}",
            schema_definition=payload_schema, schema_mode="validation" if name == "input" else "serialization",
            inventory_revision=1,
        )
    validator = ValidatorDescriptor(
        validator_ref="validator:tool", inventory_revision=1,
        input_schema_ref="schema:input", input_schema_digest=content_digest(payload_schema),
        output_schema_ref="schema:output", output_schema_digest=content_digest(payload_schema),
        validator_digest=DIGEST, source_subject_ref="source:app",
        package_digest=DIGEST, lock_digest=DIGEST, boundary_kinds=("tool",),
        adapter_ref="adapter:tool", runtime_validation_mode="bound_interface",
        ci_attestation_refs=("attestation:model",),
    )
    values = ContractDraftValues(
        family="interface", contract_id="app.tool", version="v1", definition={
            "contract_id": "app.tool", "version": "v1", "semantic_operation": "app.tool", "name": "tool",
            "summary": "Sample tool", "description": "Sample application tool", "kinds": ["tool"],
            "input_schema": payload_schema, "output_schema": payload_schema,
        },
        input_schema_ref="schema:input", output_schema_ref="schema:output",
        validator_refs=("validator:tool",), consumer_refs=("consumer:app",),
    )
    args = dict(
        scope_ref=SCOPE, principal=Principal(), values=values,
        schemas=schemas, validators={"validator:tool": validator},
        source_subject_ref="source:app", sdk_release_ref="sdk:1", adopter_ref="adopter:app",
        compiler_revision="1", ci_attestation_refs=("attestation:model",), operation_ref="operation:publish",
    )
    return catalogue, args


def test_immutable_publication_idempotency_conflict_and_concurrency():
    catalogue, args = publication()
    with ThreadPoolExecutor(max_workers=4) as pool:
        records = list(pool.map(lambda _: catalogue.publish(**args), range(8)))
    assert len({record.ref for record in records}) == 1
    original = records[0]
    changed = args["values"].model_copy(update={"definition": {**args["values"].definition, "summary": "altered"}})
    with pytest.raises(CatalogueConflict):
        catalogue.publish(**{**args, "values": changed})
    assert catalogue.repository.get(SCOPE, "contract_version", original.ref, ContractVersion) == original
    with pytest.raises(CatalogueConflict):
        catalogue.publish(**{**args, "expected_content_digest": "sha256:" + "2" * 64})


def test_alias_cas_pinned_content_withdrawal_and_permission_boundaries():
    catalogue, args = publication()
    version = catalogue.publish(**args)
    alias = catalogue.update_alias(
        scope_ref=SCOPE, principal=Principal(), alias="stable", destination_ref=version.ref,
        expected_revision=0, operation_ref="operation:alias",
    )
    assert alias.destination_digest == version.content_digest
    with pytest.raises(CatalogueConflict):
        catalogue.update_alias(scope_ref=SCOPE, principal=Principal(), alias="stable",
                               destination_ref=version.ref, expected_revision=0, operation_ref="operation:stale")
    with pytest.raises(HTTPException):
        catalogue.update_alias(scope_ref=SCOPE, principal=Principal(actions=("contracts:publish", "onboarding:apply")),
                               alias="another", destination_ref=version.ref, expected_revision=0, operation_ref="operation:deny")
    with pytest.raises(CatalogueConflict):
        catalogue.change_lifecycle(scope_ref=SCOPE, principal=Principal(), contract_ref=version.ref,
                                   state="withdrawn", expected_revision=0, operation_ref="operation:withdraw",
                                   dependency_refs=("run:retained",))


def test_generated_manifest_pins_every_exact_file_and_source_bound_adapter_template():
    import hashlib

    template = b'"""Approved application binding module; reviewed in consumer CI."""\n'
    files, manifest = generate_artifacts(
        settings={"auth": {"api_key": None}}, contracts={"contracts": []},
        references={"secret_policies": []}, provenance={"fields": []}, runtime_bindings={},
        ci_requirements={"mandatory": ["contracts"]}, source_map={"consumer": "fixed"},
        subject={"application_ref": "application:app", "source_subject_ref": "source:app"},
        wiring_template=ApprovedWiringTemplate(
            template_ref="template:app", source_subject_ref="source:app", version="1",
            expected_digest="sha256:" + hashlib.sha256(template).hexdigest(), content=template,
        ),
    )
    for item in manifest:
        assert item.size_bytes == len(files[item.filename])
        assert item.digest == "sha256:" + hashlib.sha256(files[item.filename]).hexdigest()
    assert files["generated/boundary_bindings.py"] == template


@pytest.mark.parametrize("schema", [
    {"$schema": "http://json-schema.org/draft-07/schema#", "type": "string"},
    {"$defs": {"x": {"$id": "nested.json", "type": "string"}}},
    {"$defs": {"x": {"type": "string"}}, "$ref": "#/$defs/x", "maxLength": 2},
    {"$dynamicRef": "#node"},
    {"$anchor": "node", "type": "string"},
])
def test_unsupported_uri_scope_and_active_ref_siblings_require_reviewed_adapter(schema):
    with pytest.raises(ValueError):
        validate_local_schema(schema)


def source_manifest_fixture():
    from aigp_console_api.onboarding.adopter_manifest import ApplicationSchemaManifest
    from aigp_console_api.onboarding_contracts import ArtifactRef, SourceBinding
    _, args = publication()
    schemas = args["schemas"]
    validator = args["validators"]["validator:tool"]
    input_schema = schemas["schema:input"]
    from hashlib import sha256
    artifact = ArtifactRef(artifact_ref="artifact:source", digest="sha256:" + sha256(b"x").hexdigest(), media_type="application/json", size_bytes=1,
                           schema_ref="schema:source", publisher_ref="publisher:ci")
    return ApplicationSchemaManifest(
        application_ref="application:sample", scope_ref=SCOPE, environment="environment:test",
        manifest_ref="manifest:sample", inventory_revision=1, source_subject_ref="source:app",
        source_binding=SourceBinding(repository_ref="repository:sample", revision="abc123", source_artifact=artifact,
                                     source_policy_ref="policy:source", sdk_release_ref="sdk:current"),
        sdk_release_ref="sdk:current", application_schema=input_schema, schemas=tuple(schemas.values()),
        validators=(validator,), owner_mappings=({
            "owner": "gateway", "owner_schema_ref": "schema:installed-gateway", "application_pointer": "/gateway",
            "consumer_ref": "consumer:gateway", "validator_ref": validator.validator_ref, "effect": "restart",
        },), wiring_template=artifact, source_map=artifact, source_model_ci_attestation_ref="attestation:ci",
        required_gate_refs=("gate:source-model",), installed_package_digests={"aigp-runtime": DIGEST},
    )


def attested_manifest_fixture():
    import base64
    import hashlib

    from aigp_console_api.onboarding.attestations import SourceModelExpectations, dsse_pae
    manifest_bytes = canonical_bytes(source_manifest_fixture())
    statement = {
        "_type": "https://in-toto.io/Statement/v1", "predicateType": "https://slsa.dev/provenance/v1",
        "subject": [{"name": "schema-manifest.json", "digest": {"sha256": hashlib.sha256(manifest_bytes).hexdigest()}}],
        "predicate": {
            "buildDefinition": {"buildType": "https://example.invalid/approved-source-export/v1",
                                "externalParameters": {"source_revision": "abc123"},
                                "resolvedDependencies": [{"uri": "https://example.invalid/sample.git", "digest": {"gitCommit": "abc123"}}]},
            "runDetails": {"builder": {"id": "builder:approved"}},
        },
    }
    # Whitespace is intentionally noncanonical; the verifier must authenticate
    # these bytes, not an equivalent reserialized statement.
    import json
    payload = json.dumps(statement, indent=2).encode()
    envelope = canonical_bytes({"payloadType": "application/vnd.in-toto+json",
                                "payload": base64.urlsafe_b64encode(payload).decode(),
                                "signatures": [{"keyid": "untrusted-hint", "sig": "controlled-test-signature"}]})
    expectations = SourceModelExpectations(
        artifact_name="schema-manifest.json", signer_builder_pairs=frozenset({("signer:trusted", "builder:approved")}),
        build_type="https://example.invalid/approved-source-export/v1", external_parameters={"source_revision": "abc123"},
        source_repository_uri="https://example.invalid/sample.git", source_revision="abc123",
        source_repository_ref="repository:sample", source_policy_ref="policy:source",
        application_ref="application:sample", environment="environment:test", scope_ref=SCOPE, sdk_release_ref="sdk:current",
    )
    class ControlledVerifier:
        def verify(self, *, authenticated_bytes, signatures):
            assert authenticated_bytes == dsse_pae("application/vnd.in-toto+json", payload)
            assert signatures[0].keyid == "untrusted-hint"
            return frozenset({"signer:trusted"})
    return manifest_bytes, envelope, expectations, ControlledVerifier(), statement


def test_attestation_authenticates_exact_bytes_and_source_policy_before_manifest():
    from aigp_console_api.onboarding.attestations import verified_application_manifest
    manifest, envelope, policy, verifier, _ = attested_manifest_fixture()
    result = verified_application_manifest(manifest, envelope, expectations=policy, verifier=verifier)
    assert result.application_ref == "application:sample"
    with pytest.raises(ValueError, match="exact manifest bytes"):
        verified_application_manifest(manifest + b" ", envelope, expectations=policy, verifier=verifier)


@pytest.mark.parametrize("changed", ["builder", "parameters", "revision", "predicate", "subject_name"])
def test_attestation_denies_wrong_builder_parameters_source_and_statement(changed):
    import base64

    from aigp_console_api.onboarding.attestations import verified_application_manifest
    manifest, _, policy, _, statement = attested_manifest_fixture()
    if changed == "builder":
        statement["predicate"]["runDetails"]["builder"]["id"] = "builder:untrusted"
    elif changed == "parameters":
        statement["predicate"]["buildDefinition"]["externalParameters"]["unreviewed"] = True
    elif changed == "revision":
        statement["predicate"]["buildDefinition"]["resolvedDependencies"][0]["digest"]["gitCommit"] = "other"
    elif changed == "predicate":
        statement["predicateType"] = "https://example.invalid/other"
    else:
        statement["subject"][0]["name"] = []
    payload = canonical_bytes(statement)
    envelope = canonical_bytes({"payloadType": "application/vnd.in-toto+json", "payload": base64.b64encode(payload).decode(),
                                "signatures": [{"sig": "controlled"}]})
    class ControlledVerifier:
        def verify(self, **_):
            return frozenset({"signer:trusted"})
    with pytest.raises(ValueError):
        verified_application_manifest(manifest, envelope, expectations=policy, verifier=ControlledVerifier())


def test_unverified_payload_is_not_parsed_and_unknown_manifest_fields_rejected():
    from pydantic import ValidationError

    from aigp_console_api.onboarding.adopter_manifest import ApplicationSchemaManifest
    from aigp_console_api.onboarding.attestations import verified_application_manifest
    manifest, envelope, policy, _, _ = attested_manifest_fixture()
    class RejectVerifier:
        def verify(self, **_):
            return frozenset()
    with pytest.raises(ValueError, match="trusted signer"):
        verified_application_manifest(b"not-json", envelope, expectations=policy, verifier=RejectVerifier())
    data = parse_finite_json(manifest)
    data["arbitrary_import_path"] = "untrusted.application.Factory"
    with pytest.raises(ValidationError):
        ApplicationSchemaManifest.model_validate(data)
    data.pop("arbitrary_import_path")
    data["validators"][0]["input_schema_digest"] = DIGEST
    with pytest.raises(ValidationError, match="schema digests"):
        ApplicationSchemaManifest.model_validate(data)


def compilation_fixture():
    from hashlib import sha256

    from aigp_console_api.control_configuration import canonical_owner_configuration, owner_model
    from aigp_console_api.onboarding.compiler import CompilationInputs, capability_closure
    from aigp_console_api.onboarding.configuration_models import (
        ConfigurationDraft,
        ConfigurationDraftValues,
    )
    from aigp_console_api.onboarding.service import header
    owners = capability_closure(("gateway",))
    parents = {}
    for owner in owners:
        value = {"name": "sample.boundary", "kind": "agent_to_agent", "source": "sample.a", "target": "sample.b"} if owner == "contracts" else {
            "association": {"policy_engine_arn": "arn:aws:bedrock-agentcore:us-west-2:111111111111:policy-engine/sample"},
            "cedar_policies": [{"name": "SamplePolicy", "statement": 'permit(principal, action, resource);'}],
        } if owner == "policies" else {}
        parents[owner] = canonical_owner_configuration(owner_model(owner), value)
    schemas = {owner: "schema:" + owner for owner in owners}
    rules = {owner: OwnerRuleSet(capability=owner, owner_schema_ref=schemas[owner], adopter_schema_ref="schema:application",
                                revision=1, publication_digest=content_digest(parents[owner]), rules=()) for owner in owners}
    draft = ConfigurationDraft(**header("draft:configuration", SCOPE, "principal:builder"), values=ConfigurationDraftValues(
        selected_capabilities=owners, owner_schema_refs=schemas, application_values={}, target_binding_ref="target:test",
    ))
    template = b"# source-approved application boundary consumers\n"
    return CompilationInputs(
        draft=draft, application_ref="application:sample", environment="environment:test", actor_ref="principal:builder",
        source_subject_ref="source:app", sdk_release_ref="sdk:current", adopter_ref="adopter:sample",
        parent_values=parents, rule_sets=rules, schema_refs=schemas, application_settings={"application_owned": {"mode": "sample"}},
        owner_settings_pointers={owner: "/" + owner for owner in owners if owner not in {"config", "contracts", "policies"}},
        contract_manifest={"contract_refs": []}, read_set_refs=("read-set:parents",),
        runtime_bindings={"binding_ref": "binding:approved"}, ci_requirements={"gates": ["gate:settings"]},
        source_map={"consumer": "consumer:sample"}, wiring_template=ApprovedWiringTemplate(
            "template:sample", "source:app", "1", "sha256:" + sha256(template).hexdigest(), template),
    )


def test_actual_sdk_owner_compiler_to_installed_runtime_consumer():
    from hashlib import sha256

    from agentic_harness.shared.config import (
        CompiledBindingSubject,
        CompiledBundleExpectation,
        load_compiled_configuration,
    )
    from aigp_console_api.onboarding.compiler import compile_configuration
    inputs = compilation_fixture()
    observed = []
    def application_settings_validator(values):
        assert values["application_owned"]["mode"] == "sample"
        assert values["gateway"]["policy_engine_mode"] == inputs.parent_values["gateway"]["policy_engine_mode"]
        observed.append("actual-approved-settings-consumer")
        return values
    output = compile_configuration(inputs, settings_validator=application_settings_validator)
    assert output.result.status == "ready_for_certification" and observed
    manifest_bytes = output.artifacts["bundle.manifest.json"]
    manifest = parse_finite_json(manifest_bytes)
    expected = CompiledBundleExpectation(
        bundle_digest="sha256:" + sha256(manifest_bytes).hexdigest(),
        subject=CompiledBindingSubject.model_validate(manifest["subject"]),
        generator_version=manifest["generator_version"], wiring_template_ref=manifest["wiring_template_ref"],
    )
    def approved_runtime_consumer(subject, runtime, secrets):
        assert subject.scope_ref == SCOPE and runtime["binding_ref"] == "binding:approved" and not secrets
    loaded = load_compiled_configuration(output.artifacts, expected=expected,
                                         settings_validator=application_settings_validator, binding_validator=approved_runtime_consumer)
    assert loaded.settings["application_owned"] == {"mode": "sample"}


def test_compiler_no_false_ready_and_generation_subject_includes_every_effective_input():
    from dataclasses import replace

    from aigp_console_api.onboarding.compiler import compile_configuration
    inputs = compilation_fixture()
    blocked = compile_configuration(replace(inputs, wiring_template=None), settings_validator=None)
    assert blocked.result.status == "blocked" and not blocked.artifacts
    assert {item.code for item in blocked.result.blockers} >= {"application_settings_validator_unconfigured", "approved_application_wiring_template_unconfigured"}
    original = compile_configuration(inputs, settings_validator=lambda values: values)
    changed = compile_configuration(replace(inputs, runtime_bindings={"binding_ref": "binding:changed"}), settings_validator=lambda values: values)
    assert original.result.ref != changed.result.ref
    with pytest.raises(ValueError, match="weaken|unreviewed|reviewed|inheritance|published"):
        weakened = inputs.draft.model_copy(update={"values": inputs.draft.values.model_copy(update={"application_values": {"gateway": {"enabled": True}}})})
        compile_configuration(replace(inputs, draft=weakened), settings_validator=lambda values: values)


def test_configuration_schema_cannot_be_published_as_interface():
    catalogue, args = publication()
    args["schemas"]["schema:input"] = args["schemas"]["schema:input"].model_copy(update={"schema_mode": "configuration"})
    with pytest.raises(ValueError, match="serialization modes"):
        catalogue.publish(**args)


def domain_fixture():
    import asyncio

    from fastapi import FastAPI
    from fastapi.testclient import TestClient

    from aigp_console_api.auth import DevelopmentPrincipalResolver
    from aigp_console_api.onboarding.contract_config_routes import register_contract_config_routes
    from aigp_console_api.onboarding.service import OnboardingService
    from aigp_console_api.onboarding_contracts import (
        AllocationPayload,
        AllocationPolicy,
        MutationEnvelope,
    )
    user = asyncio.run(DevelopmentPrincipalResolver()(actions="*", scopes="*", subject="sample-builder"))
    policy = AllocationPolicy(
        policy_ref="policy:sample", organisation_ref="organisation:sample", environment="environment:test",
        security_domain_ref="security-domain:local", permitted_owner_refs=("owner:sample",),
        permitted_repository_refs=("repository:sample",), permitted_data_classification_refs=("classification:test",),
        platform_baseline_ref="control:sample", platform_baseline_version=1, platform_baseline_digest=DIGEST,
        source_policy_ref="policy:source", application_ref="application:sample", scope_ref=SCOPE,
    )
    repository = MemoryOnboardingRepository()
    service = OnboardingService(repository, policies=(policy,))
    registration = service.allocate(user, "allocate-sample", MutationEnvelope[AllocationPayload](
        schema_version="aigp.onboarding.v1", expected_revision=0, payload=AllocationPayload(
            organisation_ref=policy.organisation_ref, display_name="Sample application", use_case_ref="use-case:sample",
            owner_ref="owner:sample", security_domain_ref=policy.security_domain_ref, data_classification_ref="classification:test",
            source_repository_ref="repository:sample", environment_refs=("environment:test",),
        ),
    ))
    binding = service.resolve_scope(registration.application_ref, "environment:test", user)
    app = FastAPI()
    domain = register_contract_config_routes(app, service, lambda: user)
    return service, domain, repository, user, binding, TestClient(app)


def test_domain_routes_real_cas_idempotency_scoped_reads_and_unconfigured_adapter():
    from aigp_console_api.onboarding.configuration_models import ConfigurationDraftValues
    _, _, _, _, binding, client = domain_fixture()
    prefix = f"/v1/onboarding/applications/{binding.application_ref}/environments/{binding.environment}"
    choices = client.get(prefix + "/configuration/authoring-choices")
    assert choices.status_code == 200 and choices.json()["adapter_status"] == "application_adapter_unconfigured"
    assert len(choices.json()["installed_owner_schemas"]) == 29 and choices.json()["target_choices"] == []
    values = ConfigurationDraftValues(selected_capabilities=("gateway",), owner_schema_refs={"gateway": "schema:gateway"},
                                      application_values={}, target_binding_ref="target:sample").model_dump(mode="json")
    create = {"schema_version": "aigp.onboarding.v1", "expected_revision": 0, "payload": values}
    first = client.post(prefix + "/configuration-drafts", json=create, headers={"Idempotency-Key": "create"})
    assert first.status_code == 201
    draft = first.json()
    changed = {"schema_version": "aigp.onboarding.v1", "expected_revision": 1, "subject_ref": draft["ref"],
               "payload": {**values, "application_values": {"gateway": {"enabled": True}}}}
    updated = client.put(prefix + "/configuration-drafts/" + draft["ref"], json=changed, headers={"Idempotency-Key": "update"})
    assert updated.status_code == 200 and updated.json()["revision"] == 2
    replay = client.post(prefix + "/configuration-drafts", json=create, headers={"Idempotency-Key": "create"})
    assert replay.json() == draft  # original detached response, not today's mutable draft
    listing = client.get(prefix + "/configuration-drafts?limit=1")
    assert listing.status_code == 200 and listing.json()["items"][0]["revision"] == 2
    stale = client.put(prefix + "/configuration-drafts/" + draft["ref"], json=changed, headers={"Idempotency-Key": "stale"})
    assert stale.status_code == 409
    compile_body = {"schema_version": "aigp.onboarding.v1", "expected_revision": 2, "subject_ref": draft["ref"],
                    "payload": {"source_subject_ref": "source:sample", "target_binding_ref": "target:sample", "parent_read_set_refs": []}}
    compiled = client.post(prefix + "/configuration-drafts/" + draft["ref"] + "/compile", json=compile_body,
                           headers={"Idempotency-Key": "compile"})
    assert compiled.status_code == 503
    assert client.get(prefix.replace("environment:test", "environment:other") + "/configuration-drafts").status_code == 404


def test_scoped_signed_inventory_ingestion_then_actual_schema_read_and_collision():
    from dataclasses import replace
    from hashlib import sha256

    from aigp_console_api.onboarding.adopter_manifest import SourceInventoryImportPayload
    from aigp_console_api.onboarding_contracts import ArtifactRef, MutationEnvelope
    _, domain, repository, user, binding, _ = domain_fixture()
    manifest, envelope, expectations, verifier, _ = attested_manifest_fixture()
    source = source_manifest_fixture()
    # A signed source manifest still cannot point at missing/cross-scope artifacts.
    for artifact in (source.wiring_template, source.source_map, source.source_binding.source_artifact):
        actual = artifact.model_copy(update={"digest": "sha256:" + sha256(b"x").hexdigest()})
        assert actual == artifact
        repository.put_artifact(SCOPE, artifact, b"x")
    def store(ref, data):
        artifact = ArtifactRef(artifact_ref=ref, digest="sha256:" + sha256(data).hexdigest(), media_type="application/json",
                               size_bytes=len(data), schema_ref="schema:source-model", publisher_ref="publisher:approved-ci")
        repository.put_artifact(SCOPE, artifact, data)
        return artifact
    payload = SourceInventoryImportPayload(schema_manifest=store("artifact:manifest", manifest),
                                           source_model_attestation=store("artifact:attestation", envelope))
    request = MutationEnvelope[SourceInventoryImportPayload](schema_version="aigp.onboarding.v1", expected_revision=0, payload=payload)
    with pytest.raises(HTTPException) as missing:
        domain.import_source_inventory(binding, user, "unconfigured", request)
    assert missing.value.status_code == 503
    domain.source_verification_resolver = lambda *_: (expectations, verifier)
    imported = domain.import_source_inventory(binding, user, "import", request)
    assert domain.schema(binding, source.application_schema.schema_ref) == source.application_schema
    assert domain.import_source_inventory(binding, user, "import", request) == imported
    domain.source_verification_resolver = lambda *_: (replace(expectations, scope_ref="scope:other"), verifier)
    with pytest.raises(HTTPException) as denied:
        domain.import_source_inventory(binding, user, "other-policy", request)
    assert denied.value.status_code == 409


def test_compilation_detaches_live_resolver_inputs_and_artifacts_are_scoped_readable():
    from dataclasses import replace

    from aigp_console_api.onboarding.configuration_models import (
        CompilationResult,
        ConfigurationCompilePayload,
    )
    from aigp_console_api.onboarding.service import actor
    from aigp_console_api.onboarding_contracts import MutationEnvelope
    _, domain, repository, user, binding, _ = domain_fixture()
    inputs = replace(compilation_fixture(), actor_ref=actor(user))
    repository.insert(SCOPE, "configuration_draft", inputs.draft.ref, inputs.draft)
    payload = ConfigurationCompilePayload(source_subject_ref=inputs.source_subject_ref,
                                          target_binding_ref=inputs.draft.values.target_binding_ref,
                                          parent_read_set_refs=inputs.read_set_refs)
    request = MutationEnvelope[ConfigurationCompilePayload](schema_version="aigp.onboarding.v1", expected_revision=1,
                                                            subject_ref=inputs.draft.ref, payload=payload)
    domain.configuration_resolver = lambda *_: inputs
    def changing_parent(values):
        inputs.parent_values["gateway"]["enabled"] = True
        return values
    domain.settings_validator = changing_parent
    with pytest.raises(HTTPException) as stale:
        domain.compile(binding, user, "stale-compile", request)
    assert stale.value.status_code == 409
    assert repository.list(SCOPE, "compilation", CompilationResult) == []
    # Rebuild from the current approved frozen subject, then expose every exact
    # generated artifact through the common scoped artifact service.
    fresh = replace(compilation_fixture(), actor_ref=actor(user), draft=inputs.draft)
    domain.configuration_resolver = lambda *_: fresh
    domain.settings_validator = lambda values: values
    result = domain.compile(binding, user, "ready-compile", request)
    for descriptor in result.artifact_manifest:
        artifact, content = domain.lifecycle.artifact(binding, descriptor.artifact_ref, user)
        assert artifact.digest == descriptor.digest and len(content) == descriptor.size_bytes
        with pytest.raises(HTTPException) as forbidden:
            domain.lifecycle.artifact(binding, descriptor.artifact_ref, Principal(actions=("onboarding:read",)))
        assert forbidden.value.status_code == 403
        allowed = Principal(actions=("onboarding:read", "configuration:read"))
        assert domain.lifecycle.artifact(binding, descriptor.artifact_ref, allowed) == (artifact, content)


@pytest.mark.parametrize("actions,method", [
    (("onboarding:read",), "choices"),
    (("configuration:read",), "choices"),
    (("onboarding:draft",), "draft"),
    (("configuration:draft",), "draft"),
    (("contracts:source_inventory",), "source"),
])
def test_every_domain_operation_requires_both_common_and_exact_domain_grants(actions, method):
    from aigp_console_api.onboarding.adopter_manifest import SourceInventoryImportPayload
    from aigp_console_api.onboarding.configuration_models import ConfigurationDraftValues
    from aigp_console_api.onboarding_contracts import ArtifactRef, MutationEnvelope
    _, domain, _, _, binding, _ = domain_fixture()
    restricted = Principal(actions=actions)
    with pytest.raises(HTTPException) as denied:
        if method == "choices":
            domain.authoring_choices(binding, restricted)
        elif method == "draft":
            values = ConfigurationDraftValues(selected_capabilities=("gateway",), owner_schema_refs={"gateway": "schema:gateway"},
                                              application_values={}, target_binding_ref="target:sample")
            domain.save_draft(binding, restricted, "no-grant", MutationEnvelope[ConfigurationDraftValues](
                schema_version="aigp.onboarding.v1", expected_revision=0, payload=values), kind="configuration_draft")
        else:
            artifact = ArtifactRef(artifact_ref="artifact:source", digest=DIGEST, media_type="application/json", size_bytes=1,
                                   schema_ref="schema:source", publisher_ref="publisher:ci")
            domain.import_source_inventory(binding, restricted, "no-grant", MutationEnvelope[SourceInventoryImportPayload](
                schema_version="aigp.onboarding.v1", expected_revision=0,
                payload=SourceInventoryImportPayload(schema_manifest=artifact, source_model_attestation=artifact)))
    assert denied.value.status_code == 403


def test_installed_delivery_client_matches_actual_configuration_api():
    from agentic_harness_delivery.onboarding import (
        OnboardingClient,
        OnboardingHttpResponse,
        OnboardingMutation,
    )
    _, _, _, _, binding, http = domain_fixture()
    class TestAuthenticatedTransport:
        def request(self, *, method, path, headers, body):
            result = http.request(method, path, headers=headers, content=body)
            return OnboardingHttpResponse(result.status_code, result.content, result.headers)
    scoped = OnboardingClient(TestAuthenticatedTransport()).scope(application_ref=binding.application_ref,
                                                                 environment=binding.environment)
    choices = scoped.authoring_choices()
    assert choices["scope_ref"] == SCOPE
    created = scoped.mutate(OnboardingMutation.CREATE_CONFIGURATION_DRAFT, {
        "selected_capabilities": ["gateway"], "owner_schema_refs": {"gateway": "schema:gateway"},
        "application_values": {}, "target_binding_ref": "target:sample",
    }, expected_revision=0, idempotency_key="sdk-create")
    assert scoped.read("configuration-drafts", created["ref"]) == created
    assert scoped.page("configuration-drafts").items[0] == created
