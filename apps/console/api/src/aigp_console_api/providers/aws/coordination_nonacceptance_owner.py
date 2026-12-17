"""Independent terminal resolution permission; no acceptance or native writes."""

from __future__ import annotations

import base64
from datetime import UTC, datetime
from typing import Annotated, Literal

from pydantic import AwareDatetime, Field, model_validator

from agentic_harness.governance.finops import CostReservation
from agentic_harness.shared.contracts import ImmutableSchema
from aigp_console_api.contracts import Reference
from aigp_console_api.onboarding.attestations import EnvelopeSignature, dsse_pae
from aigp_console_api.onboarding.canonical import parse_finite_json
from aigp_console_api.onboarding.coordination import (
    AUTHORIZATION_KIND,
    AUTHORIZE_ACTION,
    DISPATCH_KIND,
    REVIEW_KIND,
    STATUS_KIND,
    SUBJECT_KIND,
    TARGET_SCOPE,
    target_fence_ref,
)
from aigp_console_api.onboarding.native_budget_transition import (
    validate_nonacceptance_budget_transition,
)
from aigp_console_api.onboarding.service import actor, header, invalid
from aigp_console_api.onboarding_contracts import (
    ArtifactInventory,
    ArtifactRef,
    Digest,
    EffectiveBindingSnapshot,
    EffectRecord,
    ExecutionGrantRef,
    ModelHeader,
    OnboardingOperation,
    OnboardingPlan,
    PlanStatus,
    PositiveRevision,
    TargetFence,
    TerminalNonAcceptanceObservation,
    TerminalNonAcceptanceRecord,
    changed,
    content_digest,
)
from aigp_console_api.onboarding_repository import Check, Write
from aigp_console_api.providers.aws.coordination_owner import (
    OWNER_EVIDENCE_KIND,
    OWNER_GRANT_USE_KIND,
    NativeCoordinationOwnerGrantUse,
    NativeCoordinationPublishedEvidence,
    coordination_policy_digest,
    owner_grant_use_ref,
)

PAYLOAD_TYPE = "application/vnd.aigp.coordination-nonacceptance+json"
PERMISSION_KIND = "coordination-nonacceptance-permission"


class NativeNonAcceptanceAccounting(ImmutableSchema):
    """Sealed SDK settlement facts with no ordinary-traffic verification."""

    schema_version: Literal["aigp.native-settlement-nonacceptance.v1"]
    native_outcome: Literal["succeeded"]
    correlation_status: Literal["settled"]
    evidence_class: Literal["provider-live"]
    billing_class: Literal["application-usage"]
    request_ref: Annotated[str, Field(pattern=r"^provider-request:\S{1,480}$")]
    ledger_ref: Reference
    budget_reservations: tuple[CostReservation, ...] = Field(min_length=1, max_length=24)
    budget_committed_by_reservation: dict[Reference, str] = Field(min_length=1, max_length=24)


class NativeNonAcceptanceStatement(ImmutableSchema):
    schema_version: Literal["aigp.coordination-nonacceptance-statement.v1"]
    action: Literal["resolve-nonacceptance"]
    policy_digest: Digest
    owner_ref: Reference
    owner_grant_ref: Reference
    not_before: AwareDatetime
    expires_at: AwareDatetime
    observation: TerminalNonAcceptanceObservation
    accounting: NativeNonAcceptanceAccounting
    dispatch_receipt_digest: Digest
    historical_owner_statement_digest: Digest
    legacy_snapshot_digest: Digest
    current_source_digest: Digest
    current_configuration_digest: Digest
    current_owner_publication_revision: PositiveRevision
    current_owner_publication_digest: Digest
    read_pins_digest: Digest
    native_read_digests: dict[Reference, Digest] = Field(min_length=5, max_length=24)
    maintenance_verification_ref: Reference
    maintenance_invariant_digest: Digest
    participating_writer_inventory_digest: Digest

    @model_validator(mode="after")
    def finite_resolution(self):
        if (not 0 < (self.expires_at - self.not_before).total_seconds() <= 900
                or not self.not_before <= self.observation.observed_at
                or self.observation.expires_at > self.expires_at
                or not self.observation.dispatch_quiescent
                or not self.observation.accounting_obligations_resolved
                or not self.observation.pending_delivery_obligations_preserved
                or self.accounting.request_ref != "provider-request:" +
                    self.observation.native_operation_ref.removeprefix("provider-request:")):
            raise ValueError("Resolution requires one bounded independent permission and exact native settlement")
        return self


class NativeNonAcceptanceEnvelope(ImmutableSchema):
    payloadType: Literal["application/vnd.aigp.coordination-nonacceptance+json"]
    payload: str = Field(min_length=1, max_length=512 * 1024)
    signatures: tuple[EnvelopeSignature, ...] = Field(min_length=1, max_length=8)


class NativeNonAcceptancePermission(ModelHeader):
    policy_ref: Reference
    policy_digest: Digest
    operation_ref: Reference
    effect_ref: Reference
    evidence_artifact: ArtifactRef
    statement_digest: Digest
    state: Literal["current", "revoked"] = "current"


class NativeNonAcceptancePublicationPayload(ImmutableSchema):
    policy_ref: Reference
    evidence_artifact: ArtifactRef


def permission_ref(operation_ref, effect_ref):
    return "coordination-nonacceptance:" + content_digest((operation_ref, effect_ref))[7:]


class NativeNonAcceptanceOwner:
    """Use the installed owner policy and a separately signed resolution packet."""

    def __init__(self, owner):
        self.owner, self.composition = owner, owner.composition
        self.coordination = self.composition.coordination
        self.repository = self.composition.repository

    def statement(self, binding, policy, artifact):
        from aigp_console_api.providers.aws.approved_adapters import KmsSourceVerifier
        if artifact.schema_ref != "schema:coordination-nonacceptance-authority@v1":
            raise ValueError("Resolution cannot borrow acceptance or provider-failure authority")
        raw = self.repository.get_artifact(binding.scope_ref, artifact)
        envelope = NativeNonAcceptanceEnvelope.model_validate(parse_finite_json(raw, maximum_bytes=512 * 1024))
        payload = base64.b64decode(
            envelope.payload + "=" * (-len(envelope.payload) % 4), altchars=b"-_", validate=True)
        verifier = KmsSourceVerifier(policy.owner_signers, clients={
            signer.key_arn: self.owner._client("kms", signer.key_arn.split(":")[3])
            for signer in policy.owner_signers})
        if len(payload) > 256 * 1024 or not verifier.verify(
            authenticated_bytes=dsse_pae(envelope.payloadType, payload), signatures=envelope.signatures):
            raise ValueError("Independent current resolution signature is unavailable")
        statement = NativeNonAcceptanceStatement.model_validate(
            parse_finite_json(payload, maximum_bytes=256 * 1024))
        now = datetime.now(UTC)
        if (statement.policy_digest != coordination_policy_digest(policy)
                or statement.owner_ref != policy.owner_ref
                or statement.legacy_snapshot_digest != policy.legacy_snapshot_digest
                or statement.read_pins_digest != content_digest(policy.read_pins)
                or set(statement.native_read_digests) != {pin.ref for pin in policy.read_pins}
                or not statement.not_before <= now < statement.expires_at
                or not statement.observation.observed_at <= now < statement.observation.expires_at):
            raise ValueError("Resolution differs from its exact current policy or permission")
        return statement

    def records(self, binding, statement):
        """Authenticate retained original records without renewing their expiry."""
        c, observation = self.coordination, statement.observation
        operation = c._record(binding.scope_ref, "operation", observation.operation_ref, OnboardingOperation)
        effect = c._record(binding.scope_ref, "effect", observation.effect_ref, EffectRecord)
        plan = c._record(binding.scope_ref, "plan", operation.plan_ref, OnboardingPlan)
        snapshot = c._record(binding.scope_ref, "snapshot", observation.snapshot_ref, EffectiveBindingSnapshot)
        status = c._record(binding.scope_ref, "plan-status", "plan-status:" + plan.ref, PlanStatus)
        subjects = tuple(item for item in plan.read_set if item.subject_kind == SUBJECT_KIND)
        if len(subjects) != 1:
            raise ValueError("Resolution must retain one exact historical review")
        review = c._review(binding, subjects[0].subject_ref)
        if (subjects[0].logical_revision != review.revision
                or subjects[0].digest != review.review_digest
                or subjects[0].observed_at != review.owner_evidence.observed_at
                or subjects[0].expires_at != review.owner_evidence.expires_at):
            raise ValueError("Resolution changed the immutable dispatch review")
        authorization, auth_status = c.authorization_for_plan(binding, plan)
        grant = c._record(binding.scope_ref, "grant", operation.execution_grant_ref,
                          ExecutionGrantRef)
        receipt = c._receipt(binding, plan, operation, effect, grant, authorization)
        planned = plan.effects[0] if len(plan.effects) == 1 else None
        exact = {
            "scope_ref": binding.scope_ref, "operation_ref": operation.ref, "effect_ref": effect.ref,
            "plan_ref": plan.ref, "plan_digest": plan.plan_digest, "command_digest": operation.command_digest,
            "snapshot_ref": snapshot.ref, "snapshot_digest": snapshot.snapshot_digest,
            "source_revision": snapshot.source_revision, "sdk_release_ref": snapshot.sdk_release_ref,
            "snapshot_configuration_digest": snapshot.configuration_digest,
            "target_binding_ref": effect.target_binding_ref, "target_epoch": effect.target_epoch,
            "desired_postcondition_digest": effect.desired_postcondition_digest,
            "owner": effect.owner, "adapter_ref": effect.adapter_ref, "adapter_version": effect.adapter_version,
        }
        immutable = ("effect_id", "owner", "adapter_ref", "adapter_version", "action", "target_binding_ref",
                     "dependency_ids", "precondition", "desired_postcondition_digest")
        if (planned is None or plan.purpose != "activation" or plan.allow_removals or plan.allow_replacements
                or plan.subject.kind != "effective-binding-snapshot"
                or plan.subject.snapshot_ref != snapshot.ref or plan.subject.snapshot_digest != snapshot.snapshot_digest
                or plan.plan_digest != content_digest(plan.content()) or operation.plan_digest != plan.plan_digest
                or operation.effect_refs != (effect.ref,)
                or effect.ref != "effect:" + operation.ref + ":" + planned.effect_id
                or effect.operation_ref != operation.ref or effect.target_epoch != planned.precondition.target_epoch + 1
                or any(getattr(effect, key) != getattr(planned, key) for key in immutable)
                or any(getattr(observation, key) != value for key, value in exact.items())
                or (status.plan_ref, status.plan_digest, status.operation_ref, status.state)
                    != (plan.ref, plan.plan_digest, operation.ref, "applying")
                or operation.state not in {"reconciliation_required", "waiting_provider", "running"}
                or effect.state not in {"uncertain", "waiting_provider", "applied"}
                or effect.dispatch_at is None or not effect.dispatch_at <= observation.observed_at
                or (authorization.review_ref, authorization.review_digest)
                    != (review.ref, review.review_digest)
                or authorization.acceptance_binding != review.owner_evidence.acceptance_binding
                or receipt.receipt_digest != statement.dispatch_receipt_digest
                or grant.grant_ref != grant.ref or grant.actor_ref != operation.requested_by_ref
                or grant.allowed_effect_refs != operation.effect_refs):
            raise ValueError("Resolution changed its original plan, source, effect, receipt or permission")
        payload = parse_finite_json(self.repository.get_artifact(binding.scope_ref, planned.payload.input_artifact))
        if not isinstance(payload, dict) or payload.get("source_subject_ref") != observation.source_subject_ref:
            raise ValueError("Resolution changed the immutable payload source authority")
        target = c._record(TARGET_SCOPE, "target", target_fence_ref(authorization.acceptance_binding.identity),
                           TargetFence)
        if (target.operation_ref, target.effect_ref, target.epoch, target.target_binding_ref, target.unresolved) != (
            operation.ref, effect.ref, effect.target_epoch, effect.target_binding_ref, True):
            raise ValueError("Resolution does not own the exact current acceptance claim")
        return operation, effect, plan, review, authorization, auth_status, grant, receipt, target

    def checked(self, binding, policy, artifact, *, proof=None, principal=None):
        statement = self.statement(binding, policy, artifact)
        if principal is not None:
            self.owner._require_maintenance_reads(binding, principal, statement)
        operation, effect, plan, review, authorization, auth_status, grant, receipt, target = self.records(
            binding, statement)
        if proof is not None:
            proof = TerminalNonAcceptanceRecord.model_validate(proof.model_dump(mode="json"))
            document = parse_finite_json(self.repository.get_artifact(binding.scope_ref, proof.evidence_artifact))
            if (proof.scope_ref != binding.scope_ref or proof.revision != 1
                    or proof.observation != statement.observation
                    or not isinstance(document, dict)
                    or document.get("evidence", {}).get("resolution_authority") != artifact.model_dump(mode="json")
                    or document.get("evidence", {}).get("accounting") != statement.accounting.model_dump(mode="json")):
                raise ValueError("Resolution does not authenticate the exact sealed original read-back")
        historical = self.owner._verify_statement(
            binding, policy, authorization.owner_grant.evidence_artifact, at=receipt.created_at)
        if (content_digest(historical) != statement.historical_owner_statement_digest
                or historical.owner_grant_ref != authorization.owner_grant.owner_grant_ref
                or authorization.owner_grant.evidence_artifact != review.owner_evidence.evidence_artifact
                or statement.owner_grant_ref in {historical.owner_grant_ref, grant.ref}
                or statement.not_before <= effect.dispatch_at):
            raise ValueError("Resolution must use a distinct independent later owner permission")
        self.owner._verify_legacy_source(policy, review.legacy)
        entry = self.composition.entry(binding)
        approved = entry["approved"]
        pins = {pin.purpose: pin for pin in policy.read_pins}
        identity, tool, route = (pins[name] for name in ("workload-identity", "tool-runtime", "shared-route"))
        issuer = "https://cognito-idp." + identity.resource_arn.split(":")[3] + ".amazonaws.com/" + (
            identity.resource_arn.split(":", 5)[5].removeprefix("userpool/"))
        if (policy.acceptance_binding.workload_client_ref != "workload-client:" + content_digest(
                {"issuer": issuer, "client_id": identity.client_id})[7:]
                or policy.acceptance_binding.tool_binding_ref != "tool-binding:" + content_digest(
                    {"tool_lambda_arn": tool.resource_arn, "raw_tool_operation": policy.tool_operation})[7:]
                or policy.acceptance_binding.shared_resource_ref != route.resource_arn
                or any(pin.resource_arn.split(":")[4] != approved.account_id
                       or pin.resource_arn.split(":")[3] != approved.region for pin in policy.read_pins)):
            raise ValueError("Resolution pins differ from the exact owned native identity/account/Region")
        manifest = self.composition.manifest(binding, entry)
        if (content_digest(manifest.source_binding) != statement.current_source_digest
                or content_digest(entry["approved"]) != statement.current_configuration_digest):
            raise ValueError("Current installed source/configuration differs from resolution authority")
        current = self.repository.get(
            binding.scope_ref, OWNER_EVIDENCE_KIND, policy.owner_evidence_ref, NativeCoordinationPublishedEvidence)
        if (current is None or current.scope_ref != binding.scope_ref
                or current.policy_ref != policy.policy_ref or current.policy_digest != coordination_policy_digest(policy)
                or current.revision != statement.current_owner_publication_revision
                or content_digest(current) != statement.current_owner_publication_digest):
            raise ValueError("Current owner publication changed during resolution")
        release, infrastructure = self.owner._verify_maintenance(binding, entry, policy, statement, manifest)
        if statement.owner_grant_ref == release.verification.owner_grant_ref:
            raise ValueError("A maintenance grant cannot authorize terminal resolution")
        counter_pins = self.owner._counter_pins(policy)
        counter_refs = {pin.ref for pin in counter_pins}
        baselines = receipt.counter_baselines
        if {value.pin_ref for value in baselines} != counter_refs:
            raise ValueError("Resolution omitted an original signed dispatch counter")
        if any(reservation.allocation.application != binding.application_ref
               or reservation.allocation.environment != binding.environment
               for reservation in statement.accounting.budget_reservations):
            raise ValueError("Resolution settlement belongs to another application/environment")
        for baseline in baselines:
            pin = next(pin for pin in counter_pins if pin.ref == baseline.pin_ref)
            if (baseline.table_arn != pin.resource_arn or baseline.key != pin.item_key
                    or baseline.digest != historical.native_read_digests[pin.ref]):
                raise ValueError("Resolution changed its signed original native counter baseline")
        for pin in policy.read_pins:
            if (pin.purpose == "legacy-financial-obligation" and pin.ref not in counter_refs
                    and statement.native_read_digests[pin.ref] != historical.native_read_digests[pin.ref]):
                raise ValueError("Resolution cannot change an immutable legacy financial liability")
            if pin.ref not in counter_refs:
                self.owner._read(pin, statement.native_read_digests[pin.ref], binding=binding)
        projections = {pin.ref: self.owner._counter_projection(pin) for pin in counter_pins}
        if any(content_digest(projections[ref]) != statement.native_read_digests[ref] for ref in counter_refs):
            raise ValueError("Current native counters changed during resolution read-back")
        if counter_pins:
            accounting = statement.accounting.model_dump(mode="json")
            validate_nonacceptance_budget_transition(
                baselines, (accounting,), projections, native_read_digests=historical.native_read_digests,
                now=datetime.now(UTC))
        # Recheck released infrastructure, legacy records, current permission and
        # current publication after native I/O. Their Checks join the disposition.
        release, infrastructure = self.owner._verify_maintenance(binding, entry, policy, statement, manifest)
        checks = (
            *self.coordination._preservation_checks(binding, review),
            *self.owner._maintenance_checks(binding, release, infrastructure),
            Check(binding.scope_ref, REVIEW_KIND, review.ref, review.revision),
            Check(binding.scope_ref, AUTHORIZATION_KIND, authorization.ref, authorization.revision),
            Check(binding.scope_ref, STATUS_KIND, auth_status.ref, auth_status.revision),
            Check(binding.scope_ref, DISPATCH_KIND, receipt.ref, receipt.revision),
            Check(binding.scope_ref, OWNER_EVIDENCE_KIND, current.ref, current.revision),
        )
        now = datetime.now(UTC)
        if not statement.not_before <= now < min(statement.expires_at, statement.observation.expires_at):
            raise ValueError("Resolution permission expired during independent native I/O")
        return statement, self.coordination._unique_checks(checks)

    def publish(self, binding, principal, key, envelope):
        c, service = self.coordination, self.composition.service
        c._scope(binding, principal, action=AUTHORIZE_ACTION)
        if AUTHORIZE_ACTION not in principal.actions:
            raise invalid("Resolution publication requires the finite owner action.", status=403)
        service._create(envelope)
        _, policy = self.owner._policy(binding)
        if policy.policy_ref != envelope.payload.policy_ref:
            raise invalid("An exact approved resolution policy is required.", status=409)
        principal.require("onboarding:read", policy.legacy_scope_ref)
        previous, _, _ = service._existing(
            binding.scope_ref, "onboarding:coordination:publish-nonacceptance", principal, key, envelope)
        if previous:
            return service.replay_result(previous, NativeNonAcceptancePermission)
        try:
            statement, checks = self.checked(binding, policy, envelope.payload.evidence_artifact, principal=principal)
        except Exception:
            raise invalid("Independent current nonacceptance authority is unavailable.", status=409) from None
        record = NativeNonAcceptancePermission(
            **header(permission_ref(statement.observation.operation_ref, statement.observation.effect_ref),
                     binding.scope_ref, actor(principal)),
            policy_ref=policy.policy_ref, policy_digest=coordination_policy_digest(policy),
            operation_ref=statement.observation.operation_ref, effect_ref=statement.observation.effect_ref,
            evidence_artifact=envelope.payload.evidence_artifact, statement_digest=content_digest(statement))
        return service._commit(
            binding.scope_ref, "onboarding:coordination:publish-nonacceptance", principal, key, envelope,
            (*checks,
             self.owner._artifact_inventory_write(binding, principal, record.evidence_artifact),
             self.owner._grant_use_write(binding, principal, policy, statement, record.evidence_artifact),
             Write(binding.scope_ref, PERMISSION_KIND, record.ref, record)),
            PERMISSION_KIND, record)

    def checks(self, binding, plan, operation, effect, grant, proof):
        for kind, value in (("binding", binding), ("plan", plan), ("operation", operation),
                            ("effect", effect), ("grant", grant)):
            if (value.scope_ref != binding.scope_ref
                    or self.coordination._record(binding.scope_ref, kind, value.ref, type(value)) != value):
                raise ValueError("Resolution must bind its exact current caller context")
        _, policy = self.owner._policy(binding, effect_kind=plan.effects[0].payload.kind)
        permission = self.coordination._record(
            binding.scope_ref, PERMISSION_KIND, permission_ref(operation.ref, effect.ref),
            NativeNonAcceptancePermission)
        if (permission.policy_ref != policy.policy_ref or permission.policy_digest != coordination_policy_digest(policy)
                or permission.operation_ref != operation.ref or permission.effect_ref != effect.ref
                or permission.state != "current"):
            raise ValueError("A current exact independently published resolution permission is required")
        statement, checks = self.checked(binding, policy, permission.evidence_artifact, proof=proof)
        if content_digest(statement) != permission.statement_digest:
            raise ValueError("Resolution permission content changed")
        use = self.coordination._record(
            binding.scope_ref, OWNER_GRANT_USE_KIND, owner_grant_use_ref(policy.policy_ref, statement.owner_grant_ref),
            NativeCoordinationOwnerGrantUse)
        if (use.policy_ref != policy.policy_ref or use.policy_digest != permission.policy_digest
                or use.owner_grant_ref != statement.owner_grant_ref
                or use.statement_digest != permission.statement_digest
                or use.evidence_artifact != permission.evidence_artifact):
            raise ValueError("Resolution permission changed its one original owner grant")
        return self.coordination._unique_checks((
            *checks, Check(binding.scope_ref, PERMISSION_KIND, permission.ref, permission.revision),
            Check(binding.scope_ref, OWNER_GRANT_USE_KIND, use.ref, use.revision)))

    def revoke(self, binding, principal, ref, key, envelope):
        c, service = self.coordination, self.composition.service
        c._scope(binding, principal, action=AUTHORIZE_ACTION)
        previous, _, _ = service._existing(
            binding.scope_ref, "onboarding:coordination:revoke-nonacceptance", principal, key, envelope)
        if previous:
            return service.replay_result(previous, NativeNonAcceptancePermission)
        permission = c._record(binding.scope_ref, PERMISSION_KIND, ref, NativeNonAcceptancePermission)
        service._expected(envelope, permission)
        if permission.state != "current":
            raise invalid("Resolution permission is already revoked.", status=409)
        revoked = changed(permission, actor(principal), state="revoked")
        return service._commit(
            binding.scope_ref, "onboarding:coordination:revoke-nonacceptance", principal, key, envelope,
            (Write(binding.scope_ref, PERMISSION_KIND, revoked.ref, revoked, permission.revision),),
            PERMISSION_KIND, revoked)

    def selected(self, context):
        """A normal operation-bound permission cannot select an effect factory."""
        return self.repository.get(
            context.binding.scope_ref, PERMISSION_KIND,
            permission_ref(context.operation.ref, context.effect.ref), NativeNonAcceptancePermission)

    def read_back(self, context):
        permission = self.selected(context)
        if permission is None or permission.state != "current":
            return None
        _, policy = self.owner._policy(context.binding, effect_kind=context.plan.effects[0].payload.kind)
        statement, _ = self.checked(context.binding, policy, permission.evidence_artifact)
        if (content_digest(statement) != permission.statement_digest
                or permission.policy_digest != coordination_policy_digest(policy)
                or permission.policy_ref != policy.policy_ref
                or (statement.observation.operation_ref, statement.observation.effect_ref,
                    statement.observation.plan_ref, statement.observation.plan_digest)
                    != (context.operation.ref, context.effect.ref, context.plan.ref, context.plan.plan_digest)):
            raise ValueError("Published resolution does not own the exact retained attempt")
        # This is the signed original-reader observation, with original times.
        # Reading it never renews its source, permission or expiry.
        from aigp_console_api.providers.aws.application_onboarding import artifact
        descriptor, raw = artifact({
            "observation": statement.observation.model_dump(mode="json"),
            "evidence": {
                "resolution_authority": permission.evidence_artifact.model_dump(mode="json"),
                "accounting": statement.accounting.model_dump(mode="json"),
            },
        }, schema_ref="schema:terminal-nonacceptance-evidence@v1")
        record = TerminalNonAcceptanceRecord(
            **header("nonacceptance-verification:" + content_digest(
                (permission.ref, permission.statement_digest))[7:],
                context.binding.scope_ref, "service:aigp-native-verifier"),
            observation=statement.observation, evidence_artifact=descriptor)
        self.repository.put_artifact(context.binding.scope_ref, descriptor, raw)
        inventory = ArtifactInventory(
            **header(descriptor.artifact_ref, context.binding.scope_ref, "service:aigp-native-verifier"),
            artifact=descriptor, required_read_actions=("onboarding:artifact:read",))
        previous = self.repository.get(context.binding.scope_ref, "artifact", inventory.ref, ArtifactInventory)
        if previous is not None and previous.artifact != descriptor:
            raise ValueError("Sealed nonacceptance evidence conflicts with immutable inventory")
        if previous is None:
            self.repository.insert(context.binding.scope_ref, "artifact", inventory.ref, inventory)
        return record
