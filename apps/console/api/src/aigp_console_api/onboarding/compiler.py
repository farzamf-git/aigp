"""Pure owner-aware compiler. Provider discovery and application validation are injected ports."""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass
from datetime import UTC, datetime

from agentic_harness.core.capabilities import CAPABILITIES, CAPABILITY_BY_NAME
from aigp_console_api.control_configuration import (
    canonical_owner_configuration,
    owner_model,
    reject_secret_values,
)
from aigp_console_api.onboarding.canonical import (
    CANONICALIZATION_VERSION,
    canonical_bytes,
    content_digest,
    parse_finite_json,
)
from aigp_console_api.onboarding.configuration_models import (
    BindingSlot,
    CompilationBlocker,
    CompilationResult,
    ConfigurationDraft,
    FieldProvenance,
    OwnerRuleSet,
    ResolvedBinding,
    SecretReferencePolicy,
)
from aigp_console_api.onboarding.generated_artifacts import (
    ApprovedWiringTemplate,
    generate_artifacts,
)
from aigp_console_api.onboarding.inheritance import pointer_set, resolve_owner

COMPILER_VERSION = "aigp-configuration-v1"
# These owners may govern platform metadata without writing fields into an
# application's Settings. Application-consuming owners still require signed wiring.
PLATFORM_ONLY_CONFIGURATION_OWNERS = frozenset({
    "core", "config", "contracts", "policies", "ci", "cd", "deployment", "rag", "iam", "testing",
})


@dataclass(frozen=True)
class CompilationInputs:
    """Server-resolved trusted inputs, never a browser request body."""
    draft: ConfigurationDraft
    application_ref: str
    environment: str
    actor_ref: str
    source_subject_ref: str
    sdk_release_ref: str
    adopter_ref: str
    parent_values: dict[str, dict]
    rule_sets: dict[str, OwnerRuleSet]
    schema_refs: dict[str, str]
    application_settings: dict
    owner_settings_pointers: dict[str, str]
    contract_manifest: dict
    read_set_refs: tuple[str, ...]
    slots: tuple[BindingSlot, ...] = ()
    resolved_bindings: tuple[ResolvedBinding, ...] = ()
    secret_policies: tuple[SecretReferencePolicy, ...] = ()
    runtime_bindings: dict | None = None
    ci_requirements: dict | None = None
    source_map: dict | None = None
    wiring_template: ApprovedWiringTemplate | None = None


@dataclass(frozen=True)
class CompilationOutput:
    result: CompilationResult
    artifacts: dict[str, bytes]


def capability_closure(selected):
    selected = set(selected)
    unknown = selected - CAPABILITY_BY_NAME.keys()
    if unknown:
        raise ValueError("Unknown capability in selected application")
    selected |= {capability.name for capability in CAPABILITIES if capability.required}
    pending = list(selected)
    while pending:
        name = pending.pop()
        for required in CAPABILITY_BY_NAME[name].dependencies:
            if required not in selected:
                selected.add(required)
                pending.append(required)
    return tuple(capability.name for capability in CAPABILITIES if capability.name in selected)


def compile_configuration(
    inputs: CompilationInputs,
    *,
    settings_validator: Callable[[dict], dict] | None,
    now: datetime | None = None,
) -> CompilationOutput:
    """Validate and assemble a new detached artifact; no imports from the use case."""
    now = now or datetime.now(UTC)
    if not inputs.environment.startswith("environment:"):
        raise ValueError("Canonical environment reference is required")
    draft = inputs.draft
    closure = capability_closure(draft.values.selected_capabilities)
    if set(closure) != set(draft.values.selected_capabilities):
        raise ValueError("Selected capabilities omit required dependency closure")
    if inputs.schema_refs != draft.values.owner_schema_refs:
        raise ValueError("Owner schema inventory differs from the exact draft")
    if set(inputs.schema_refs) != set(closure):
        raise ValueError("Owner schema inventory must cover exactly the selected capability closure")
    if set(inputs.owner_settings_pointers) - set(closure):
        raise ValueError("Application mapping contains an unselected owner")
    slot_refs = [slot.slot_ref for slot in inputs.slots]
    if len(slot_refs) != len(set(slot_refs)) or set(slot_refs) != set(draft.values.output_slot_refs):
        raise ValueError("Output slots differ from the approved selected references")
    if any(slot.owner not in closure or slot.owner not in inputs.rule_sets for slot in inputs.slots):
        raise ValueError("Output slot belongs to an unselected or unconfigured owner")
    blockers = []
    provenance = []
    settings = parse_finite_json(canonical_bytes(inputs.application_settings))
    reject_secret_values(settings)
    effective = {}
    for owner in closure:
        if owner not in inputs.rule_sets or owner not in inputs.parent_values:
            blockers.append(CompilationBlocker(code="owner_baseline_or_rule_missing", owner=owner))
            continue
        rule_set = inputs.rule_sets[owner]
        if rule_set.owner_schema_ref != inputs.schema_refs.get(owner):
            raise ValueError("Rule set and owner schema inventory differ")
        child = draft.values.application_values.get(owner, {})
        if len(canonical_bytes(child)) > 64_000:
            raise ValueError("Owner configuration exceeds the approved byte limit")
        reject_secret_values(child)
        merged, fields = resolve_owner(owner, inputs.parent_values[owner], child, rule_set)
        validated = canonical_owner_configuration(owner_model(owner), merged)
        effective[owner] = validated
        provenance.extend(fields)
        pointer = inputs.owner_settings_pointers.get(owner)
        if pointer is not None:
            # The fixed adopter mapping writes only declared generic fields.
            # Extended application section values remain source-owned and are
            # validated together by the full Settings adapter below.
            for field, value in validated.items():
                pointer_set(settings, pointer + "/" + field.replace("~", "~0").replace("/", "~1"), value)
        elif owner not in PLATFORM_ONLY_CONFIGURATION_OWNERS:
            blockers.append(CompilationBlocker(code="application_consumer_mapping_missing", owner=owner))
    resolved = {binding.slot_ref: binding for binding in inputs.resolved_bindings}
    if len(resolved) != len(inputs.resolved_bindings):
        raise ValueError("Duplicate resolved output binding")
    unresolved = []
    for slot in inputs.slots:
        binding = resolved.get(slot.slot_ref)
        if binding is None:
            unresolved.append(slot)
            continue
        if (
            binding.scope_ref != draft.scope_ref or slot.scope_ref != draft.scope_ref
            or binding.account_ref != slot.account_ref or binding.region != slot.region
            or binding.resource_type != slot.expected_resource_type
        ):
            raise ValueError("Resolved output does not match its approved owner/target/scope")
        for pointer in slot.consumer_pointers:
            pointer_set(settings, pointer, binding.value)
            provenance.append(FieldProvenance(
                owner=slot.owner, pointer=pointer, origin="verified_output",
                rule_operation="verified_output", rule_set_digest=inputs.rule_sets[slot.owner].publication_digest,
                effect="provider_effect", inherited=False, changed=True,
            ))
    if set(resolved) - {slot.slot_ref for slot in inputs.slots}:
        raise ValueError("Unrequested output binding cannot enter final configuration")
    if set(draft.values.secret_policy_refs) != {policy.ref for policy in inputs.secret_policies}:
        raise ValueError("Secret policies differ from the approved selected references")
    if any(policy.purpose == "temporal_codec" and policy.version_selection != "pinned" for policy in inputs.secret_policies):
        raise ValueError("Single-key historical codec requires a pinned retained key policy")
    if settings_validator is None:
        blockers.append(CompilationBlocker(code="application_settings_validator_unconfigured"))
    if inputs.wiring_template is None:
        blockers.append(CompilationBlocker(code="approved_application_wiring_template_unconfigured"))
    elif not blockers and not unresolved:
        # The trusted registered adapter is pure; never call the ambient YAML loader.
        settings = settings_validator(settings)
        reject_secret_values(settings)
        settings = parse_finite_json(canonical_bytes(settings))
    read_set = tuple(inputs.read_set_refs)
    subject = {
        "application_ref": inputs.application_ref, "environment": inputs.environment,
        "scope_ref": draft.scope_ref,
        "target_binding_ref": draft.values.target_binding_ref,
        "source_subject_ref": inputs.source_subject_ref, "sdk_release_ref": inputs.sdk_release_ref,
        "adopter_ref": inputs.adopter_ref, "compiler_revision": COMPILER_VERSION,
    }
    input_subject = {
        **subject, "draft_ref": draft.ref, "draft_revision": draft.revision,
        "draft": draft.values, "parent_values": inputs.parent_values,
        "rules": inputs.rule_sets, "read_set_refs": read_set,
        "base_settings": inputs.application_settings, "contracts": inputs.contract_manifest,
        "owner_settings_pointers": inputs.owner_settings_pointers,
        "runtime_bindings": inputs.runtime_bindings, "ci_requirements": inputs.ci_requirements,
        "source_map": inputs.source_map,
        "resolved_bindings": inputs.resolved_bindings, "slots": inputs.slots,
        "secret_policies": inputs.secret_policies,
        "wiring_template": None if inputs.wiring_template is None else {
            "template_ref": inputs.wiring_template.template_ref,
            "source_subject_ref": inputs.wiring_template.source_subject_ref,
            "version": inputs.wiring_template.version,
            "expected_digest": inputs.wiring_template.expected_digest,
        },
    }
    input_digest = content_digest(input_subject)
    subject["compilation_ref"] = "compilation:" + input_digest.removeprefix("sha256:")
    status = "blocked" if blockers else "planning" if unresolved else "ready_for_certification"
    # No runnable Settings artifact is emitted for planning/blocked input.
    artifacts, descriptors = ({}, ()) if status != "ready_for_certification" else generate_artifacts(
        settings=settings, contracts=inputs.contract_manifest,
        references={"bindings": inputs.resolved_bindings, "secret_policies": inputs.secret_policies},
        provenance={"fields": provenance, "read_set_refs": read_set},
        runtime_bindings=inputs.runtime_bindings or {}, ci_requirements=inputs.ci_requirements or {},
        source_map=inputs.source_map or {}, subject=subject,
        wiring_template=inputs.wiring_template,
    )
    result = CompilationResult(
        ref="compilation:" + input_digest.removeprefix("sha256:"), scope_ref=draft.scope_ref,
        revision=1, created_at=now, updated_at=now,
        created_by_ref=inputs.actor_ref, updated_by_ref=inputs.actor_ref,
        input_digest=input_digest, draft_ref=draft.ref, draft_revision=draft.revision,
        compiler_revision=COMPILER_VERSION, canonicalization_revision=CANONICALIZATION_VERSION,
        source_subject_ref=inputs.source_subject_ref, sdk_release_ref=inputs.sdk_release_ref,
        adopter_ref=inputs.adopter_ref, target_binding_ref=draft.values.target_binding_ref,
        read_set_refs=read_set, selected_capabilities=closure,
        rule_set_digests={owner: rules.publication_digest for owner, rules in inputs.rule_sets.items()},
        contract_manifest_digest=content_digest(inputs.contract_manifest),
        configuration_digest=content_digest(settings) if status == "ready_for_certification" else None,
        reference_digest=content_digest({"bindings": inputs.resolved_bindings, "secrets": inputs.secret_policies}),
        provenance=tuple(provenance), unresolved_slots=tuple(unresolved),
        secret_policy_refs=draft.values.secret_policy_refs, artifact_manifest=descriptors,
        status=status, blockers=tuple(blockers),
    )
    return CompilationOutput(result, artifacts)
