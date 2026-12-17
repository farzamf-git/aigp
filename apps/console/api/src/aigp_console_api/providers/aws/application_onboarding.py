"""Use-case-neutral host bridge for deployment-pinned application adapters."""

from __future__ import annotations

import re
from contextvars import ContextVar
from copy import deepcopy
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from types import SimpleNamespace
from typing import Literal
from uuid import uuid4

from pydantic import create_model, model_validator

from agentic_harness.shared.contracts import ImmutableSchema
from aigp_console_api.control_configuration import reject_secret_values
from aigp_console_api.onboarding.adopter_manifest import ApprovedSourceInventory
from aigp_console_api.onboarding.attestations import verified_application_manifest
from aigp_console_api.onboarding.compiler import (
    PLATFORM_ONLY_CONFIGURATION_OWNERS,
    CompilationInputs,
    compile_configuration,
)
from aigp_console_api.onboarding.configuration_models import (
    CompilationResult,
    ConfigurationCompilePayload,
    ConfigurationDraft,
)
from aigp_console_api.onboarding.contract_config_routes import (
    ConfigurationAuthoringChoices,
    ContractConfigurationService,
)
from aigp_console_api.onboarding.coordination import CoordinationService
from aigp_console_api.onboarding.coordination_contracts import CoordinationBinding
from aigp_console_api.onboarding.executor import (
    TARGET_SCOPE,
    Completed,
    Failed,
    NonAccepted,
    RegisteredEffect,
    Started,
    Uncertain,
    current_remaining_execution_seconds,
)
from aigp_console_api.onboarding.generated_artifacts import ApprovedWiringTemplate
from aigp_console_api.onboarding.platform import (
    ActorAuthority,
    PlatformExecutionAuthority,
    artifact,
    profile_for,
    registration_configuration_digest,
)
from aigp_console_api.onboarding.schema_inventory import installed_owner_inventory
from aigp_console_api.onboarding.service import actor, header, invalid
from aigp_console_api.onboarding.workflow_windows import ORDINARY_WORKFLOW_WINDOW_SECONDS
from aigp_console_api.onboarding_contracts import (
    ArtifactInventory,
    EffectiveBindingSnapshot,
    ExecutionGrantRef,
    PlanPreview,
    ReadSetSubject,
    TargetFence,
    TerminalFailureObservation,
    TerminalFailureRecord,
    TerminalNonAcceptanceObservation,
    TerminalNonAcceptanceRecord,
    VerificationRecord,
    content_digest,
)
from aigp_console_api.providers.aws.approved_adapters import (
    KmsSourceVerifier,
    load_approved_factory,
    source_expectations,
)
from aigp_console_api.providers.aws.coordination_owner import NativeCoordinationOwnerPort

_COMPILE_ADAPTER = ContextVar("aigp_approved_application_compile_adapter", default=None)
_FACTORY_KEYS = frozenset({"settings_validator", "configuration_values", "authoring_choices",
                          "planners", "effects"})
_STATUS_KEYS = {
    "completed": {"state", "reason_code"},
    "uncertain": {"state", "reason_code"},
    "failed": {"state", "reason_code"},
    "not_accepted": {"state", "reason_code"},
    "started": {"state", "external_operation_ref", "provider_profile_ref", "poll_policy_ref"},
}


@dataclass(frozen=True)
class RetainedNonAcceptanceReader:
    """Deployment-owned original-source reader; cannot start or verify effects.

    Opt-in construction is internal. Browser JSON cannot select callbacks,
    source/configuration replacements, native targets or proof truth values.
    """

    scope_ref: str
    snapshot_ref: str
    snapshot_digest: str
    source_subject_ref: str
    source_revision: str
    sdk_release_ref: str
    snapshot_configuration_digest: str
    reader_digest: str
    approved_configuration_digest: str
    approved_configuration: dict
    reader: object

    def __post_init__(self):
        if (not callable(self.reader)
                or not isinstance(self.reader_digest, str)
                or re.fullmatch(r"sha256:[0-9a-f]{64}", self.reader_digest) is None
                or content_digest(self.approved_configuration) != self.approved_configuration_digest):
            raise ValueError("Retained recovery reader requires its exact original configuration")


class NativeContractConfigurationService(ContractConfigurationService):
    def __init__(self, composition):
        self.composition = composition
        super().__init__(
            composition.service, source_verification_resolver=composition.source_verification,
            configuration_resolver=composition.compilation_inputs,
            settings_validator=self.validate_selected_settings,
            authoring_choices_resolver=composition.authoring_choices,
        )

    def validate_selected_settings(self, settings):
        entry = _COMPILE_ADAPTER.get()
        if entry is None:
            raise ValueError("An exact approved application validator is required")
        return entry["hooks"]["settings_validator"](deepcopy(settings))

    def compile(self, binding, principal, key, envelope):
        entry = self.composition.entry(binding)
        token = _COMPILE_ADAPTER.set(entry)
        try:
            return super().compile(binding, principal, key, envelope)
        finally:
            _COMPILE_ADAPTER.reset(token)


class NativeApplicationExecutionGrant(ExecutionGrantRef):
    """Prospective native permission; historical records retain their parser."""

    issuer_ref: Literal["issuer:aigp-approved-application"]

    @model_validator(mode="after")
    def bounded_native_permission(self):
        if not 0 < (self.expires_at - self.not_before).total_seconds() \
                <= ORDINARY_WORKFLOW_WINDOW_SECONDS:
            raise ValueError("Native application execution permission exceeds twenty minutes")
        return self


class NativeApplicationAuthority(PlatformExecutionAuthority):
    """Current human write authority plus independently scoped recovery reads."""

    def __init__(self, composition, previous):
        super().__init__(composition.service, composition.configuration, previous.principal_resolver)
        self.composition, self.previous = composition, previous

    def _entry(self, plan, binding):
        entry = self.composition.entry(binding, required=False)
        if entry is None or plan.purpose not in entry["approved"].allowed_purposes:
            return None
        return entry

    def _current_source(self, binding, entry):
        try:
            self.composition.manifest(binding, entry)
        except Exception:
            raise invalid("Current approved source authority is unavailable.", status=403) from None

    def approve(self, principal, plan, binding):
        entry = self._entry(plan, binding)
        if entry is None:
            return self.previous.approve(principal, plan, binding)
        principal.require("onboarding:approve", binding.scope_ref)
        self._current_source(binding, entry)
        if principal.identity.security_domain_id != binding.security_domain_ref:
            raise invalid("Approval identity differs from the approved security domain.", status=403)
        for effect in plan.effects:
            self.composition.check_native_effect(effect, binding, plan.purpose)
            for action in effect.precondition.required_grant_actions:
                principal.require(action, binding.scope_ref)

    def issue(self, principal, plan, binding, approval, effect_refs):
        entry = self._entry(plan, binding)
        if entry is None:
            return self.previous.issue(principal, plan, binding, approval, effect_refs)
        principal.require("onboarding:apply", binding.scope_ref)
        current = self.principal_resolver(principal.identity)
        self._current_identity(principal.identity, current.identity, binding)
        current.require("onboarding:apply", binding.scope_ref)
        decisions = []
        for effect in plan.effects:
            self.composition.check_native_effect(effect, binding, plan.purpose)
            decisions.extend(current.require(action, binding.scope_ref)
                             for action in effect.precondition.required_grant_actions)
        now, ref = datetime.now(UTC), "grant:" + str(uuid4())
        expiry = min(now + timedelta(seconds=ORDINARY_WORKFLOW_WINDOW_SECONDS), plan.expires_at)
        if principal.identity.expires_at is not None:
            expiry = min(expiry, principal.identity.expires_at)
        if expiry <= now:
            raise invalid("Authenticated identity expired before grant issuance.", status=403)
        identity_ref = "actor-authority:" + ref
        authority = ActorAuthority(
            **header(identity_ref, binding.scope_ref, actor(principal)), identity=principal.identity,
            approved_configuration_digest=registration_configuration_digest(self.configuration),
            authorization_decision_ref=content_digest(decisions),
        )
        self.service.repository.insert(binding.scope_ref, "actor-authority", identity_ref, authority)
        return NativeApplicationExecutionGrant(
            **header(ref, binding.scope_ref, actor(principal)), grant_ref=ref,
            issuer_ref="issuer:aigp-approved-application", approved_plan_ref=plan.ref,
            approved_plan_digest=plan.plan_digest, actor_ref=actor(principal),
            allowed_effect_refs=effect_refs, not_before=now, expires_at=expiry,
            authorization_evidence_ref=identity_ref,
        )

    def authorize(self, grant, plan, effect, binding, *, mutation):
        entry = self._entry(plan, binding)
        if entry is None:
            return self.previous.authorize(grant, plan, effect, binding, mutation=mutation)
        self.composition.check_native_effect(effect, binding, plan.purpose)
        if not mutation:
            # Current immutable native composition + exact target ownership is
            # the recovery service's read authority, never a human grant renewal.
            return
        now = datetime.now(UTC)
        if (not grant.not_before <= now < grant.expires_at <= plan.expires_at
                or not 0 < (grant.expires_at - grant.not_before).total_seconds()
                <= ORDINARY_WORKFLOW_WINDOW_SECONDS):
            raise invalid("Native execution permission is expired or exceeds twenty minutes.", status=403)
        authority = self.service.repository.get(
            binding.scope_ref, "actor-authority", grant.authorization_evidence_ref, ActorAuthority)
        if (authority is None or authority.approved_configuration_digest
                != registration_configuration_digest(self.configuration)
                or actor(SimpleNamespace(identity=authority.identity)) != grant.actor_ref):
            raise invalid("Current native execution authority differs from its approved scope.", status=403)
        self._current_source(binding, entry)
        current = self.principal_resolver(authority.identity)
        self._current_identity(authority.identity, current.identity, binding)
        current.require("onboarding:apply", binding.scope_ref)
        for action in effect.precondition.required_grant_actions:
            current.require(action, binding.scope_ref)


class NativeEffectBridge:
    def __init__(self, composition, kind):
        self.composition, self.kind = composition, kind

    def descriptor(self, binding):
        return self.composition.entry(binding)["descriptors"][self.kind]

    def _context(self, context):
        entry = self.composition.entry(context.binding)
        self.composition.check_native_effect(context.effect, context.binding, context.plan.purpose)
        value = self.composition.context(context.binding, entry, payload=deepcopy(context.provider_payload.data))
        value.update(plan=context.plan.model_dump(mode="json"), operation=context.operation.model_dump(mode="json"),
                     effect=context.effect.model_dump(mode="json"), grant=context.grant.model_dump(mode="json"))
        if callable(context.assert_current_dispatch_authority):
            value["assert_current_dispatch_authority"] = context.assert_current_dispatch_authority
        return value

    def _status(self, result):
        if not isinstance(result, dict) or set(result) != _STATUS_KEYS.get(result.get("state"), set()):
            raise ValueError("Native effect returned an invalid bounded lifecycle status")
        reason = result.get("reason_code")
        if reason is not None and (not isinstance(reason, str) or not 1 <= len(reason) <= 128
                                  or not all(c.isalnum() or c in "_.:-" for c in reason)):
            raise ValueError("Native effect reason must be a content-free bounded code")
        if result["state"] == "completed":
            return Completed(reason)
        if result["state"] == "uncertain":
            return Uncertain(reason)
        if result["state"] == "failed":
            return Failed(reason)
        if result["state"] == "not_accepted":
            return NonAccepted(reason)
        if any(not isinstance(result[key], str) or not 1 <= len(result[key]) <= 512
               for key in ("external_operation_ref", "provider_profile_ref", "poll_policy_ref")):
            raise ValueError("Native external lifecycle references must be bounded")
        return Started(result["external_operation_ref"], result["provider_profile_ref"], result["poll_policy_ref"])

    def start(self, context):
        return self._status(self.descriptor(context.binding)["start"](self._context(context)))

    def poll(self, context, external):
        if self._retained_reader(context) is not None or self._published_nonacceptance(context):
            return NonAccepted("acceptance_delivery_unverifiable")
        return self._status(self.descriptor(context.binding)["poll"](self._context(context), external.model_dump(mode="json")))

    def reconcile(self, context):
        if self._retained_reader(context) is not None or self._published_nonacceptance(context):
            return NonAccepted("acceptance_delivery_unverifiable")
        return self._status(self.descriptor(context.binding)["reconcile"](self._context(context)))

    def _published_nonacceptance(self, context):
        owner = getattr(self.composition, "coordination_owner", None)
        selected = getattr(owner, "selected_nonacceptance", None)
        return selected(context) is not None if callable(selected) else False

    def _retained_reader(self, context):
        if context.plan.subject.kind != "effective-binding-snapshot":
            return None
        snapshot = self.composition.repository.get(
            context.binding.scope_ref, "snapshot", context.plan.subject.snapshot_ref,
            EffectiveBindingSnapshot,
        )
        if snapshot is None or snapshot.snapshot_digest != context.plan.subject.snapshot_digest:
            raise ValueError("Retained recovery snapshot is unavailable or changed")
        matches = tuple(value for value in self.composition.retained_recovery_readers
                        if value.scope_ref == context.binding.scope_ref
                        and value.snapshot_ref == snapshot.ref)
        if not matches:
            return None
        if len(matches) != 1:
            raise ValueError("Retained recovery selection must be unique")
        selected = matches[0]
        if (
            (selected.snapshot_digest, selected.source_revision, selected.sdk_release_ref,
             selected.snapshot_configuration_digest)
            != (snapshot.snapshot_digest, snapshot.source_revision, snapshot.sdk_release_ref,
                snapshot.configuration_digest)
            or content_digest(selected.approved_configuration) != selected.approved_configuration_digest
        ):
            raise ValueError("Retained recovery cannot use another source, SDK or configuration")
        return selected

    def read_back_nonacceptance(self, context):
        selected = self._retained_reader(context)
        if selected is None:
            owner = getattr(self.composition, "coordination_owner", None)
            read = getattr(owner, "read_back_nonacceptance", None)
            return read(context) if callable(read) else None
        # Keep the old source's payload/configuration. Do not call _context(),
        # which chooses the currently installed application composition.
        value = selected.reader({
            "binding": context.binding.model_dump(mode="json"),
            "plan": context.plan.model_dump(mode="json"),
            "operation": context.operation.model_dump(mode="json"),
            "effect": context.effect.model_dump(mode="json"),
            "grant": context.grant.model_dump(mode="json"),
            "payload": deepcopy(context.provider_payload.data),
            "approved_config": deepcopy(selected.approved_configuration),
            "source_subject_ref": selected.source_subject_ref,
            "source_revision": selected.source_revision,
            "sdk_release_ref": selected.sdk_release_ref,
            "recovery_reader_digest": selected.reader_digest,
            "recovery_configuration_digest": selected.approved_configuration_digest,
        })
        if self._retained_reader(context) is not selected:
            raise ValueError("Retained recovery selection changed during independent read-back")
        fields = set(TerminalNonAcceptanceObservation.model_fields)
        if not isinstance(value, dict) or set(value) != fields | {"evidence"}:
            raise ValueError("Nonacceptance requires its distinct closed owner contract")
        observation = TerminalNonAcceptanceObservation.model_validate(
            {key: item for key, item in value.items() if key != "evidence"})
        if (observation.source_subject_ref != selected.source_subject_ref
                or observation.recovery_reader_digest != selected.reader_digest
                or observation.recovery_configuration_digest != selected.approved_configuration_digest):
            raise ValueError("Nonacceptance changed its exact retained source authority")
        if not isinstance(value["evidence"], dict) or not value["evidence"]:
            raise ValueError("Nonacceptance requires independent current original evidence")
        reject_secret_values(value["evidence"])
        descriptor, data = artifact(
            {"observation": observation.model_dump(mode="json"), "evidence": value["evidence"]},
            schema_ref="schema:terminal-nonacceptance-evidence@v1",
        )
        record = TerminalNonAcceptanceRecord(
            **header("nonacceptance-verification:" + str(uuid4()), context.binding.scope_ref,
                     "service:aigp-native-verifier"),
            observation=observation, evidence_artifact=descriptor,
        )
        self.composition.repository.put_artifact(context.binding.scope_ref, descriptor, data)
        inventory = ArtifactInventory(
            **header(descriptor.artifact_ref, context.binding.scope_ref, "service:aigp-native-verifier"),
            artifact=descriptor, required_read_actions=("onboarding:artifact:read",),
        )
        previous = self.composition.repository.get(
            context.binding.scope_ref, "artifact", inventory.ref, ArtifactInventory)
        if previous is not None and previous.artifact != descriptor:
            raise ValueError("Native nonacceptance artifact conflicts with immutable inventory")
        if previous is None:
            self.composition.repository.insert(context.binding.scope_ref, "artifact", inventory.ref, inventory)
        return record

    def read_back(self, context):
        values = self.descriptor(context.binding)["read_back"](self._context(context))
        if not isinstance(values, (list, tuple)) or not 1 <= len(values) <= 32:
            raise ValueError("Independent native read-back requires bounded verification records")
        proofs = []
        for value in values:
            if not isinstance(value, dict) or set(value) != {
                "subject_ref", "subject_digest", "check_id", "check_version", "source",
                "outcome", "observed_at", "expires_at", "coverage", "evidence",
            }:
                raise ValueError("Native verification must use the closed read-back schema")
            reject_secret_values(value["evidence"])
            if (value["subject_ref"] != context.effect.target_binding_ref
                    or value["subject_digest"] != context.effect.desired_postcondition_digest):
                raise ValueError("Native read-back proof differs from its exact reviewed postcondition")
            proof, data = artifact(value["evidence"], schema_ref="schema:native-acceptance-evidence@v1")
            self.composition.repository.put_artifact(context.binding.scope_ref, proof, data)
            inventory = ArtifactInventory(
                **header(proof.artifact_ref, context.binding.scope_ref, "service:aigp-native-verifier"),
                artifact=proof, required_read_actions=("onboarding:artifact:read",),
            )
            previous = self.composition.repository.get(context.binding.scope_ref, "artifact", inventory.ref, ArtifactInventory)
            if previous is not None and previous.artifact != proof:
                raise ValueError("Native immutable verification artifact conflicts")
            if previous is None:
                self.composition.repository.insert(context.binding.scope_ref, "artifact", inventory.ref, inventory)
            record = VerificationRecord(
                **header("verification:" + str(uuid4()), context.binding.scope_ref, "service:aigp-native-verifier"),
                **{key: val for key, val in value.items() if key != "evidence"},
                evidence_artifact=proof,
            )
            now = datetime.now(UTC)
            if not record.observed_at <= now < record.expires_at or (record.expires_at - record.observed_at).total_seconds() > ORDINARY_WORKFLOW_WINDOW_SECONDS:
                raise ValueError("Native verification must have current bounded read-back evidence")
            proofs.append(record)
        return tuple(proofs)

    def read_back_failure(self, context):
        reader = self.descriptor(context.binding).get("read_back_failure")
        if reader is None:
            return None
        value = reader(self._context(context))
        if value is None:
            return None
        fields = set(TerminalFailureObservation.model_fields)
        if not isinstance(value, dict) or set(value) != fields | {"evidence"}:
            raise ValueError("Native terminal failure must use its separate closed schema")
        observation = TerminalFailureObservation.model_validate(
            {key: val for key, val in value.items() if key != "evidence"})
        if not isinstance(value["evidence"], dict) or not value["evidence"]:
            raise ValueError("Native terminal failure requires independent owner evidence")
        reject_secret_values(value["evidence"])
        descriptor, data = artifact(
            {"observation": observation.model_dump(mode="json"), "evidence": value["evidence"]},
            schema_ref="schema:provider-terminal-failure-evidence@v1",
        )
        record = TerminalFailureRecord(
            **header("failure-verification:" + str(uuid4()), context.binding.scope_ref,
                     "service:aigp-native-verifier"),
            observation=observation, evidence_artifact=descriptor,
        )
        self.composition.repository.put_artifact(context.binding.scope_ref, descriptor, data)
        inventory = ArtifactInventory(
            **header(descriptor.artifact_ref, context.binding.scope_ref, "service:aigp-native-verifier"),
            artifact=descriptor, required_read_actions=("onboarding:artifact:read",),
        )
        previous = self.composition.repository.get(context.binding.scope_ref, "artifact", inventory.ref, ArtifactInventory)
        if previous is not None and previous.artifact != descriptor:
            raise ValueError("Native immutable failure evidence conflicts")
        if previous is None:
            self.composition.repository.insert(context.binding.scope_ref, "artifact", inventory.ref, inventory)
        return record


class ApprovedApplicationComposition:
    def __init__(self, service, configuration, *, loader=load_approved_factory, kms_clients=None,
                 coordination_clients=None, retained_recovery_readers=()):
        self.service, self.repository, self.configuration = service, service.repository, configuration
        self.entries = {}
        self.retained_recovery_readers = tuple(retained_recovery_readers)
        if (any(not isinstance(value, RetainedNonAcceptanceReader)
                for value in self.retained_recovery_readers)
                or len({(value.scope_ref, value.snapshot_ref) for value in self.retained_recovery_readers})
                != len(self.retained_recovery_readers)):
            raise ValueError("Retained recovery readers require finite unique original selections")
        self.effect_metadata = {}
        self.coordination_owner = NativeCoordinationOwnerPort(self, clients=coordination_clients)
        self.coordination = CoordinationService(service, owner_port=self.coordination_owner)
        for approved in configuration.application_adapters:
            profile = next((p for p in configuration.profiles if (
                p.allocation_policy.application_ref, p.allocation_policy.environment, p.allocation_policy.scope_ref
            ) == (approved.application_ref, approved.environment, approved.scope_ref)), None)
            if profile is None:
                raise ValueError("Native adapter has no exact deployment-approved allocation profile")
            factory = loader(approved.installation)
            hooks = factory(deepcopy(approved.configuration))
            if not isinstance(hooks, dict) or set(hooks) - _FACTORY_KEYS or not callable(hooks.get("settings_validator")):
                raise ValueError("Native adapter must return only the fixed approved host hooks")
            entry = {"approved": approved, "profile": profile, "hooks": dict(hooks),
                     "verifier": KmsSourceVerifier(approved.source.signers, clients=kms_clients)}
            if approved.scope_ref in self.entries:
                raise ValueError("Native adapter scope is already composed")
            self.entries[approved.scope_ref] = entry
            self._register_effects(entry)
        if not self.entries:
            return
        previous_authority = service.authority
        if not isinstance(previous_authority, PlatformExecutionAuthority):
            raise ValueError("Native adapter requires current approved platform authority")
        self.previous_planners = dict(service.planners)
        purposes = set(purpose for entry in self.entries.values() for purpose in entry["hooks"].get("planners", {}))
        for purpose in purposes:
            service.planners[purpose] = self.planner(purpose)
        previous_read_set = service.read_set_resolver
        service.read_set_resolver = lambda binding, subject: self.read_set(binding, subject, previous_read_set)
        service.authority = NativeApplicationAuthority(self, previous_authority)
        service.contract_configuration_service = NativeContractConfigurationService(self)
        service.application_adapter_composition = self
        service.coordination_service = self.coordination
        self.previous_validator = service.validator
        service.validator = self.validate_onboarding_draft

    def entry(self, binding, *, required=True):
        entry = self.entries.get(binding.scope_ref)
        if entry is None:
            if required:
                raise invalid("Approved application adapter is unavailable.", "application_adapter_unavailable", 503)
            return None
        approved = entry["approved"]
        if (binding.application_ref, binding.environment, binding.scope_ref) != (
            approved.application_ref, approved.environment, approved.scope_ref
        ):
            raise invalid("Approved application adapter differs from the exact scope.", status=403)
        profile_for(self.configuration, binding)
        return entry

    def context(self, binding, entry, *, payload=None):
        approved = entry["approved"]
        def put_artifact(document, schema_ref):
            reject_secret_values(document)
            descriptor, data = artifact(document, schema_ref=schema_ref, publisher="service:aigp-approved-adapter")
            self.repository.put_artifact(binding.scope_ref, descriptor, data)
            inventory = ArtifactInventory(
                **header(descriptor.artifact_ref, binding.scope_ref, "service:aigp-approved-adapter"),
                artifact=descriptor, required_read_actions=("onboarding:artifact:read",),
            )
            old = self.repository.get(binding.scope_ref, "artifact", inventory.ref, ArtifactInventory)
            if old is not None and old.artifact != descriptor:
                raise ValueError("Native immutable artifact inventory conflicts")
            if old is None:
                self.repository.insert(binding.scope_ref, "artifact", inventory.ref, inventory)
            return descriptor.model_dump(mode="json")
        def current_target_epoch(identity):
            if identity not in approved.allowed_target_identities:
                raise ValueError("Native planner target is outside its exact approved identities")
            import hashlib
            ref = "target-fence:" + hashlib.sha256(identity.encode()).hexdigest()
            fence = self.repository.get(TARGET_SCOPE, "target", ref, TargetFence)
            return 0 if fence is None else fence.epoch
        result = {"binding": binding.model_dump(mode="json"), "approved_config": deepcopy(approved.configuration),
                  "payload": deepcopy(payload), "put_artifact": put_artifact,
                  "current_target_epoch": current_target_epoch}
        remaining = current_remaining_execution_seconds()
        if remaining is not None:
            result["remaining_execution_seconds"] = remaining
        return result

    def source_verification(self, binding, payload, principal):
        entry = self.entry(binding)
        approved = entry["approved"]
        if (payload.schema_manifest, payload.source_model_attestation) != (
            approved.source.schema_manifest, approved.source.source_model_attestation
        ):
            raise invalid("Source inventory differs from its pinned approved artifacts.", status=409)
        return source_expectations(approved, entry["profile"]), entry["verifier"]

    def source_package_binding(self, binding, entry):
        """Separate original signed schema authority from owned private code.

        This is deployment configuration, never a browser-supplied permission.
        Current installation/factory checks still use the actual approved private
        package and tree. Only an exact validated continuation can select the
        predecessor digest for the unchanged original signed schema manifest.
        """
        approved = entry["approved"]
        if binding.scope_ref != approved.scope_ref:
            raise ValueError("Signed schema package requires its exact current owned scope")
        continuations = tuple(
            value for value in getattr(self.configuration, "coordination_runtime_continuations", ())
            if (value.scope_ref, value.adapter_ref) == (binding.scope_ref, approved.adapter_ref))
        if len(continuations) > 1:
            raise ValueError("Signed schema package continuation is not uniquely owned")
        current_digest = approved.installation.package_artifact_digest
        signed_digest, continuation_ref = current_digest, None
        if continuations:
            value = continuations[0]
            if value.policy_ref not in {policy.policy_ref for policy in approved.coordination_policies}:
                raise ValueError("Signed schema package continuation has no exact current policy")
            signed_digest = value.signed_schema_package_digest(approved, value.policy_ref)
            continuation_ref = value.continuation_ref
        return {
            "signed_schema_package_digest": signed_digest,
            "current_installation_package_digest": current_digest,
            "current_installation_tree_digest": approved.installation.tree_digest,
            "current_approved_adapter_digest": content_digest(approved),
            "owned_private_code_continuation_ref": continuation_ref,
        }

    def manifest(self, binding, entry):
        approved = entry["approved"]
        record = self.repository.get(binding.scope_ref, "source_inventory",
                                     approved.source.source_inventory_ref, ApprovedSourceInventory)
        if record is None or (record.schema_manifest, record.source_model_attestation) != (
            approved.source.schema_manifest, approved.source.source_model_attestation
        ):
            raise invalid("The approved signed source inventory is not imported.", status=409)
        manifest = verified_application_manifest(
            self.repository.get_artifact(binding.scope_ref, record.schema_manifest),
            self.repository.get_artifact(binding.scope_ref, record.source_model_attestation),
            expectations=source_expectations(approved, entry["profile"]), verifier=entry["verifier"],
        )
        package_binding = self.source_package_binding(binding, entry)
        if (manifest.source_subject_ref != approved.source.source_subject_ref
                or manifest.installed_package_digests.get(approved.installation.distribution)
                != package_binding["signed_schema_package_digest"]):
            raise ValueError("Signed source inventory differs from its approved installed package")
        return manifest

    def authoring_choices(self, binding, principal):
        entry = self.entry(binding)
        manifest = self.manifest(binding, entry)
        approved = entry["approved"]
        extra = entry["hooks"].get("authoring_choices")
        choices = extra(self.context(binding, entry)) if callable(extra) else {}
        if not isinstance(choices, dict) or set(choices) - {"required_inputs"}:
            raise ValueError("Consumer authoring choices cannot replace approved schemas or authority")
        return ConfigurationAuthoringChoices(
            application_ref=binding.application_ref, environment=binding.environment,
            scope_ref=binding.scope_ref, adapter_status="approved_application_adapter",
            required_inputs=choices.get("required_inputs", ()),
            installed_owner_schemas=installed_owner_inventory(source_subject_ref="source:installed-aigp-sdk"),
            approved_application_schemas=manifest.schemas, rule_sets=approved.rule_sets,
            parent_profiles=approved.parent_profiles,
            target_choices=({"ref": approved.target_binding_ref, "label": "Approved deployment target",
                             "revision": 1, "digest": approved.configuration_digest},),
            source_choices=({"ref": manifest.source_subject_ref, "label": "Verified application source",
                             "revision": manifest.inventory_revision, "digest": approved.source.schema_manifest.digest},),
        )

    def compilation_inputs(self, binding, draft, payload, principal):
        entry = self.entry(binding)
        approved, hooks = entry["approved"], entry["hooks"]
        if (payload.target_binding_ref != approved.target_binding_ref
                or payload.source_subject_ref != approved.source.source_subject_ref
                or payload.parent_read_set_refs != approved.parent_read_set_refs):
            raise invalid("Compilation differs from approved target/source/parent authority.", status=409)
        manifest = self.manifest(binding, entry)
        parent_values = {p.owner: p.values for p in approved.parent_profiles}
        rules = {r.capability: r for r in approved.rule_sets}
        selected = set(draft.values.selected_capabilities)
        if selected - parent_values.keys() or selected - rules.keys():
            raise invalid("Selected owners lack an approved parent or rule.", status=409)
        owner_mappings = {mapping.owner: mapping for mapping in manifest.owner_mappings}
        parent_schemas = {p.owner: p.schema_ref for p in approved.parent_profiles}
        if any(
            draft.values.owner_schema_refs.get(owner) != parent_schemas[owner]
            or rules[owner].owner_schema_ref != parent_schemas[owner]
            or (
                owner not in owner_mappings
                and owner not in PLATFORM_ONLY_CONFIGURATION_OWNERS
            )
            or (
                owner in owner_mappings
                and owner_mappings[owner].owner_schema_ref != parent_schemas[owner]
            )
            for owner in selected
        ):
            raise invalid("Signed owner mappings differ from approved parent and schema authority.", status=409)
        context = self.context(binding, entry, payload=payload.model_dump(mode="json"))
        context["draft"] = draft.model_dump(mode="json")
        resolved = hooks["configuration_values"](context) if callable(hooks.get("configuration_values")) else {
            "application_settings": deepcopy(approved.configuration.get("application_settings", {})),
            "runtime_bindings": deepcopy(approved.configuration.get("runtime_bindings", {})),
            "ci_requirements": deepcopy(approved.configuration.get("ci_requirements", {})),
        }
        if not isinstance(resolved, dict) or set(resolved) != {"application_settings", "runtime_bindings", "ci_requirements"}:
            raise ValueError("Consumer configuration values cannot replace source, rules, or targets")
        source_map = self.repository.get_artifact(binding.scope_ref, manifest.source_map)
        from aigp_console_api.onboarding.canonical import parse_finite_json
        template = self.repository.get_artifact(binding.scope_ref, manifest.wiring_template)
        return CompilationInputs(
            draft=draft, application_ref=binding.application_ref, environment=binding.environment,
            actor_ref=actor(principal), source_subject_ref=manifest.source_subject_ref,
            sdk_release_ref=manifest.sdk_release_ref, adopter_ref=approved.adapter_ref,
            parent_values={k: parent_values[k] for k in selected},
            rule_sets={k: rules[k] for k in selected}, schema_refs=draft.values.owner_schema_refs,
            application_settings=resolved["application_settings"],
            owner_settings_pointers={m.owner: m.application_pointer for m in manifest.owner_mappings
                                     if m.owner in selected and m.application_pointer is not None},
            contract_manifest={"schema_manifest_ref": manifest.manifest_ref,
                               "source_inventory_ref": approved.source.source_inventory_ref,
                               "contract_refs": draft.values.contract_refs},
            read_set_refs=approved.parent_read_set_refs, runtime_bindings=resolved["runtime_bindings"],
            ci_requirements=resolved["ci_requirements"], source_map=parse_finite_json(source_map),
            wiring_template=ApprovedWiringTemplate(
                template_ref=manifest.wiring_template.artifact_ref, source_subject_ref=manifest.source_subject_ref,
                version=str(manifest.inventory_revision), expected_digest=manifest.wiring_template.digest,
                content=template,
            ),
        )

    def validate_onboarding_draft(self, draft, binding, principal, payload):
        entry = self.entry(binding, required=False)
        if entry is None:
            if self.previous_validator is None:
                raise invalid("An approved application validator is unavailable.", status=503)
            return self.previous_validator(draft, binding, principal, payload)
        principal.require("configuration:read", binding.scope_ref)
        approved = entry["approved"]
        manifest = self.manifest(binding, entry)
        if ((draft.values.source_revision, draft.values.sdk_release_ref) != (
                manifest.source_binding.revision, manifest.sdk_release_ref)
                or len(draft.values.owner_configuration_draft_refs) != 1
                or payload.source_attestation_ref not in {
                    None, approved.source.source_model_attestation.artifact_ref,
                    manifest.source_model_ci_attestation_ref,
                }):
            raise invalid("Draft source/SDK/compilation authority differs from its signed inventory.", status=409)
        configuration_draft = self.service.record(binding, "configuration_draft",
            draft.values.owner_configuration_draft_refs[0], ConfigurationDraft)
        bundle_inventory = self.service.record(binding, "artifact", draft.values.system_manifest_ref, ArtifactInventory)
        from aigp_console_api.onboarding.canonical import parse_finite_json
        bundle = parse_finite_json(self.repository.get_artifact(binding.scope_ref, bundle_inventory.artifact))
        if (not isinstance(bundle, dict) or bundle.get("schema_version") != "aigp.generated-bundle.v1"
                or not isinstance(bundle.get("subject"), dict)):
            raise invalid("Onboarding requires the exact generated bundle manifest.", status=409)
        compilation_ref = bundle["subject"].get("compilation_ref")
        if not isinstance(compilation_ref, str):
            raise invalid("Generated bundle has no exact compilation reference.", status=409)
        compilation = self.service.record(binding, "compilation", compilation_ref, CompilationResult)
        if (compilation.status != "ready_for_certification" or compilation.blockers or compilation.unresolved_slots
                or compilation.draft_ref != configuration_draft.ref
                or compilation.draft_revision != configuration_draft.revision
                or set(compilation.selected_capabilities) != set(draft.values.selected_capability_ids)
                or compilation.source_subject_ref != manifest.source_subject_ref
                or compilation.sdk_release_ref != manifest.sdk_release_ref
                or compilation.target_binding_ref != approved.target_binding_ref):
            raise invalid("Onboarding compilation is missing, stale or not ready for certification.", status=409)
        resolved = self.compilation_inputs(binding, configuration_draft, ConfigurationCompilePayload(
            source_subject_ref=manifest.source_subject_ref, parent_read_set_refs=approved.parent_read_set_refs,
            target_binding_ref=approved.target_binding_ref), principal)
        fresh = compile_configuration(resolved, settings_validator=entry["hooks"]["settings_validator"],
                                      now=compilation.created_at)
        stable = {"ref", "scope_ref", "input_digest", "draft_ref", "draft_revision", "compiler_revision",
                  "canonicalization_revision", "source_subject_ref", "sdk_release_ref", "adopter_ref",
                  "target_binding_ref", "read_set_refs", "selected_capabilities", "rule_set_digests",
                  "contract_manifest_digest", "configuration_digest", "reference_digest", "provenance",
                  "unresolved_slots", "secret_policy_refs", "artifact_manifest", "status", "blockers"}
        if fresh.result.model_dump(include=stable) != compilation.model_dump(include=stable):
            raise invalid("Current compiler authority changed; compile and certify a fresh bundle.", status=409)
        matched_manifest = False
        for item in compilation.artifact_manifest:
            inventory = self.service.record(binding, "artifact", item.artifact_ref, ArtifactInventory)
            if (inventory.artifact.digest != item.digest or inventory.artifact.size_bytes != item.size_bytes
                    or self.repository.get_artifact(binding.scope_ref, inventory.artifact) != fresh.artifacts[item.filename]):
                raise invalid("Generated bundle bytes differ from the exact current compiler output.", status=409)
            if item.filename == "bundle.manifest.json":
                matched_manifest = inventory.artifact == bundle_inventory.artifact
        if not matched_manifest:
            raise invalid("Draft manifest differs from the exact compilation bundle.", status=409)
        now = datetime.now(UTC)
        parents = tuple(ReadSetSubject(subject_ref=p.ref, subject_kind="approved-parent-profile",
            logical_revision=p.revision, digest=p.digest, observed_at=now,
            invalidation_rule_ref="rule:exact-approved-parent-profile") for p in approved.parent_profiles)
        read_set = (*parents,
            ReadSetSubject(subject_ref=approved.adapter_ref, subject_kind="approved-application-adapter",
                logical_revision=1, digest=content_digest(approved), observed_at=now,
                invalidation_rule_ref="rule:exact-approved-application-adapter"),
            ReadSetSubject(subject_ref=configuration_draft.ref, subject_kind="application-configuration-draft",
                logical_revision=configuration_draft.revision, digest=content_digest(configuration_draft.values),
                observed_at=now, invalidation_rule_ref="rule:exact-current-configuration-draft"),
            ReadSetSubject(subject_ref=compilation.ref, subject_kind="application-compilation",
                logical_revision=compilation.revision, digest=compilation.input_digest, observed_at=now,
                invalidation_rule_ref="rule:exact-current-compilation"),
            ReadSetSubject(subject_ref=binding.ref, subject_kind="environment-binding",
                logical_revision=binding.revision, observed_at=now,
                invalidation_rule_ref="rule:exact-environment-binding-revision"))
        self.service.assert_read_set(binding, read_set)
        values = dict(draft_ref=draft.ref, draft_revision=draft.revision,
            source_revision=manifest.source_binding.revision, sdk_release_ref=manifest.sdk_release_ref,
            compiler_version=compilation.compiler_revision, canonical_artifact=bundle_inventory.artifact,
            system_digest=bundle_inventory.artifact.digest,
            effective_control_digest=content_digest({"parents": approved.parent_profiles, "rules": approved.rule_sets}),
            configuration_digest=compilation.configuration_digest,
            contract_manifest_digest=compilation.contract_manifest_digest,
            reference_digest=compilation.reference_digest, parent_provenance=parents, resolved_bindings=(),
            secret_reference_policy_ref="secret-reference-policy:approved-native:none", read_set=read_set)
        digest = content_digest({"binding": binding.ref, "compilation": compilation.input_digest, **values})
        return EffectiveBindingSnapshot(**header("snapshot:" + digest.removeprefix("sha256:"), binding.scope_ref,
            actor(principal)), **values, snapshot_digest=digest)

    def _register_effects(self, entry):
        approved, hooks = entry["approved"], entry["hooks"]
        planners, effects = hooks.get("planners", {}), hooks.get("effects", {})
        if not isinstance(planners, dict) or not isinstance(effects, dict):
            raise ValueError("Native planner/effect registrations must be fixed mappings")
        if set(planners) - set(approved.allowed_purposes) or any(not callable(v) for v in planners.values()):
            raise ValueError("Native planner exceeds approved lifecycle authority")
        for kind, descriptor in effects.items():
            keys = {"owner", "adapter_ref", "adapter_version", "actions", "purposes", "destructive",
                    "replacement", "payload_schema", "start", "poll", "reconcile", "read_back",
                    "ownership_validator", "target_identity_resolver"}
            optional = {"read_back_failure", "coordination_binding_resolver"}
            if (not isinstance(kind, str) or not isinstance(descriptor, dict)
                    or not keys <= set(descriptor) or set(descriptor) - keys - optional
                    or ("read_back_failure" in descriptor and not callable(descriptor["read_back_failure"]))
                    or ("coordination_binding_resolver" in descriptor
                        and not callable(descriptor["coordination_binding_resolver"]))
                    or descriptor["owner"] not in approved.allowed_owners
                    or not set(descriptor["actions"]) <= set(approved.allowed_actions)
                    or not set(descriptor["purposes"]) <= set(approved.allowed_purposes)
                    or any(not callable(descriptor[name]) for name in (
                        "start", "poll", "reconcile", "read_back", "ownership_validator", "target_identity_resolver"))
                    or type(descriptor["destructive"]) is not bool or type(descriptor["replacement"]) is not bool):
                raise ValueError("Native effect registration exceeds its exact reviewed authority")
            policy = next((policy for policy in approved.coordination_policies
                           if policy.effect_kind == kind), None)
            if ("coordination_binding_resolver" in descriptor) != (policy is not None):
                raise ValueError("Scoped native effects require an independent approved owner policy")
            from aigp_console_api.onboarding.schema_inventory import validate_local_schema
            validate_local_schema(descriptor["payload_schema"])
            metadata = {name: descriptor[name] for name in (
                "owner", "adapter_ref", "adapter_version", "actions", "purposes", "destructive",
                "replacement", "payload_schema")}
            entry.setdefault("descriptors", {})[kind] = dict(descriptor)
            entry.setdefault("effect_kinds", set()).add(kind)
            existing = self.service.adapters.get(kind)
            if existing is not None:
                if (not isinstance(existing.adapter, NativeEffectBridge)
                        or existing.adapter.composition is not self
                        or self.effect_metadata[kind] != metadata):
                    raise ValueError("Native effect kind conflicts with an existing owner registration")
                continue
            self.effect_metadata[kind] = deepcopy(metadata)
            from pydantic import model_validator
            schema = deepcopy(descriptor["payload_schema"])
            def validate_payload(cls, value, *, _schema=schema):
                import jsonschema
                jsonschema.Draft202012Validator(_schema).validate(value)
                return {"data": value}
            payload_model = create_model("ApprovedNativePayload", __base__=ImmutableSchema,
                data=(dict, ...), __validators__={"approved_schema": model_validator(mode="before")(validate_payload)})
            def scoped_context(effect, binding, _kind=kind):
                current_entry = self.entry(binding)
                current_descriptor = current_entry.get("descriptors", {}).get(_kind)
                if current_descriptor is None:
                    raise ValueError("Native effect belongs to another approved application scope")
                value = self.context(binding, current_entry, payload=effect.model_dump(mode="json"))
                value["effect"] = effect.model_dump(mode="json")
                return current_entry, current_descriptor, value
            def ownership(effect, binding, _context=scoped_context):
                _entry, current_descriptor, value = _context(effect, binding)
                current_descriptor["ownership_validator"](value)
            def identity(effect, binding, _context=scoped_context):
                current_entry, current_descriptor, value = _context(effect, binding)
                target = current_descriptor["target_identity_resolver"](value)
                if target not in current_entry["approved"].allowed_target_identities:
                    raise ValueError("Native effect target is outside approved deployment authority")
                return target
            def coordinated_identity(effect, binding, _context=scoped_context, _kind=kind):
                current_entry, current_descriptor, value = _context(effect, binding)
                policy = next((policy for policy in current_entry["approved"].coordination_policies
                               if policy.effect_kind == _kind), None)
                if policy is None:
                    raise ValueError("Native coordination policy is unavailable")
                declared = CoordinationBinding.model_validate(
                    current_descriptor["coordination_binding_resolver"](value))
                target = current_descriptor["target_identity_resolver"](value)
                if (declared != policy.acceptance_binding or target != declared.identity
                        or target not in current_entry["approved"].allowed_target_identities):
                    raise ValueError("Consumer identity differs from independently approved owner authority")
                return target
            self.service.adapters[kind] = RegisteredEffect(
                owner=descriptor["owner"], adapter_ref=descriptor["adapter_ref"],
                adapter_version=descriptor["adapter_version"], actions=frozenset(descriptor["actions"]),
                purposes=frozenset(descriptor["purposes"]), payload_model=payload_model,
                adapter=NativeEffectBridge(self, kind), ownership_validator=ownership,
                target_identity_resolver=identity if policy is None else coordinated_identity,
                destructive=descriptor["destructive"], replacement=descriptor["replacement"],
                coordination_guard=None if policy is None else self.coordination,
            )

    def check_native_effect(self, effect, binding, purpose):
        entry = self.entry(binding)
        registration = next((r for kind, r in self.service.adapters.items()
                             if kind in entry.get("effect_kinds", ())
                             and r.adapter_ref == effect.adapter_ref), None)
        if (registration is None or purpose not in registration.purposes
                or effect.owner != registration.owner or effect.adapter_version != registration.adapter_version
                or effect.action not in registration.actions
                or effect.action not in effect.precondition.required_grant_actions):
            raise invalid("Effect is outside its exact approved application adapter.", status=403)
        registration.validate_effect(effect, binding)
        registration.target_identity(effect, binding)

    def planner(self, purpose):
        def plan(payload, binding, principal):
            entry = self.entry(binding, required=False)
            hook = None if entry is None else entry["hooks"].get("planners", {}).get(purpose)
            if hook is None:
                previous = self.previous_planners.get(purpose)
                if previous is None:
                    raise invalid("An approved application planner is unavailable.", status=503)
                return previous(payload, binding, principal)
            context = self.context(binding, entry, payload=payload.model_dump(mode="json"))
            manifest = self.manifest(binding, entry)
            selector = getattr(payload, "coordination_review_ref", None)
            if entry["approved"].coordination_policies and purpose == "activation":
                if selector is None:
                    raise invalid("Scoped acceptance requires an explicitly selected owner review.",
                                  "coordination_review_required", 409)
                review = self.coordination.get_review(binding, principal, selector)
                if not any(
                    policy.acceptance_binding == review.owner_evidence.acceptance_binding
                    and policy.legacy_snapshot_digest == review.legacy.digest
                    for policy in entry["approved"].coordination_policies
                ):
                    raise invalid("Review differs from the current approved owner policy.", status=409)
                context["coordination_review_subject"] = self.coordination.read_subject(
                    binding, selector).model_dump(mode="json")
            elif selector is not None:
                raise invalid("A coordination selector requires an approved scoped acceptance policy.", status=409)
            snapshot = None
            declared = getattr(payload.subject, "approved_source_binding", None)
            if declared is not None and declared != manifest.source_binding:
                raise invalid("Native plan source differs from its signed approved inventory.", status=409)
            if payload.subject.kind == "effective-binding-snapshot":
                snapshot = self.service.record(binding, "snapshot", payload.subject.snapshot_ref, EffectiveBindingSnapshot)
                if (snapshot.source_revision, snapshot.sdk_release_ref) != (
                        manifest.source_binding.revision, manifest.sdk_release_ref):
                    raise invalid("Native snapshot differs from its approved source and SDK.", status=409)
            preview = PlanPreview.model_validate(hook(context))
            authority = ReadSetSubject(
                subject_ref=entry["approved"].adapter_ref, subject_kind="approved-application-adapter",
                logical_revision=1, digest=content_digest(entry["approved"]), observed_at=datetime.now(UTC),
                invalidation_rule_ref="rule:exact-approved-application-adapter",
            )
            inherited = () if snapshot is None else snapshot.read_set
            host_subjects = {item.subject_ref: item for item in (*inherited, authority)}
            external_read_set = []
            semantic_fields = {"subject_kind", "logical_revision", "digest", "provider_version",
                               "unsupported_precondition_policy_ref"}
            for item in preview.read_set:
                host_item = host_subjects.get(item.subject_ref)
                if host_item is None:
                    external_read_set.append(item)
                elif item.model_dump(include=semantic_fields) != host_item.model_dump(include=semantic_fields):
                    raise ValueError("Native planner cannot replace host-owned snapshot or adapter authority")
            if authority.subject_ref not in {item.subject_ref for item in inherited}:
                inherited = (*inherited, authority)
            preview = PlanPreview.model_validate({
                **preview.model_dump(mode="json"), "read_set": (*external_read_set, *inherited),
            })

            for effect in preview.effects:
                self.check_native_effect(effect, binding, purpose)
            if not preview.effects:
                raise invalid("Native plans require actual verified boundary effects.", status=409)
            return preview
        return plan

    def read_set(self, binding, subject, previous):
        if subject.subject_kind == "coordination-review":
            return self.coordination.resolve_read_subject(binding, subject)
        if subject.subject_kind in {"approved-coordination-policy", "coordination-owner-evidence"}:
            return self.coordination_owner.resolve_read_subject(binding, subject)
        entry = self.entry(binding, required=False)
        if entry is not None:
            if subject.subject_kind == "application-configuration-draft":
                record = self.repository.get(binding.scope_ref, "configuration_draft", subject.subject_ref, ConfigurationDraft)
                return None if record is None else SimpleNamespace(revision=record.revision, digest=content_digest(record.values))
            if subject.subject_kind == "application-compilation":
                record = self.repository.get(binding.scope_ref, "compilation", subject.subject_ref, CompilationResult)
                return None if record is None else SimpleNamespace(revision=record.revision, digest=record.input_digest)
            for profile in entry["approved"].parent_profiles:
                if subject.subject_ref == profile.ref:
                    return SimpleNamespace(revision=profile.revision, digest=profile.digest)
            if subject.subject_ref == entry["approved"].adapter_ref:
                return SimpleNamespace(revision=1, digest=content_digest(entry["approved"]))
        return None if previous is None else previous(binding, subject)
