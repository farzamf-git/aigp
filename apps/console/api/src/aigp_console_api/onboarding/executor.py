"""Resumable, current-authority effect coordination with durable uncertainty.

The coordinator never deploys images itself. Registered application/provider
ports own all native behavior, payload validation and independent read-back.
"""

from __future__ import annotations

import hashlib
import re
from contextlib import contextmanager
from contextvars import ContextVar
from dataclasses import dataclass
from datetime import UTC, datetime
from typing import Protocol

from fastapi import HTTPException
from pydantic import BaseModel

from aigp_console_api.onboarding.canonical import parse_finite_json
from aigp_console_api.onboarding.coordination_contracts import CoordinationDispatchReceipt
from aigp_console_api.onboarding.service import event_kind, header, invalid
from aigp_console_api.onboarding_contracts import (
    ApplicationAdmission,
    CommandResult,
    EffectiveBindingSnapshot,
    EffectRecord,
    EnvironmentBinding,
    ExecutionGrantRef,
    ExternalOperationRecord,
    OnboardingJob,
    OnboardingOperation,
    OnboardingPlan,
    OperationEvent,
    PlanStatus,
    TargetFence,
    TerminalFailureRecord,
    TerminalNonAcceptanceRecord,
    VerificationRecord,
    changed,
    content_digest,
)
from aigp_console_api.onboarding_repository import Check, Write

TARGET_SCOPE = "onboarding-target-coordination"
WORKER_ACTOR = "service:aigp-onboarding-worker"
_EXECUTION_BUDGET = ContextVar("aigp_onboarding_execution_budget", default=None)


@contextmanager
def execution_budget(callback=None):
    """Bind a trusted worker deadline for this invocation, never request JSON."""
    if callback is not None and not callable(callback):
        raise ValueError("Execution budget requires a trusted callable or None")
    token = _EXECUTION_BUDGET.set(callback)
    try:
        yield
    finally:
        _EXECUTION_BUDGET.reset(token)


def current_remaining_execution_seconds():
    return _EXECUTION_BUDGET.get()


@dataclass(frozen=True)
class Completed:
    reason_code: str = "provider_completed"


@dataclass(frozen=True)
class Started:
    external_operation_ref: str
    provider_profile_ref: str
    poll_policy_ref: str


@dataclass(frozen=True)
class Uncertain:
    reason_code: str


@dataclass(frozen=True)
class Failed:
    """Known provider failure; independent owner resolution is still required."""

    reason_code: str

    def __post_init__(self):
        if not isinstance(self.reason_code, str) or not re.fullmatch(
            r"[a-zA-Z0-9_.:-]{1,128}", self.reason_code
        ):
            raise ValueError("Provider failure requires a bounded content-free reason")


@dataclass(frozen=True)
class NonAccepted:
    """Terminal acceptance failure, never a provider-failed or verified outcome."""

    reason_code: str

    def __post_init__(self):
        if not isinstance(self.reason_code, str) or not re.fullmatch(
            r"acceptance_[a-zA-Z0-9_.:-]{1,116}", self.reason_code
        ):
            raise ValueError("Nonacceptance requires its separate bounded reason domain")


@dataclass(frozen=True)
class ExecutionContext:
    binding: EnvironmentBinding
    plan: OnboardingPlan
    operation: OnboardingOperation
    effect: EffectRecord
    grant: ExecutionGrantRef
    provider_payload: BaseModel
    assert_current_dispatch_authority: object | None = None


class EffectAdapter(Protocol):
    def start(self, context: ExecutionContext) -> Completed | Started | Uncertain | Failed | NonAccepted: ...
    def poll(self, context: ExecutionContext, external: ExternalOperationRecord) -> Completed | Started | Uncertain | Failed | NonAccepted: ...
    def reconcile(self, context: ExecutionContext) -> Completed | Started | Uncertain | Failed | NonAccepted: ...
    def read_back(self, context: ExecutionContext) -> tuple[VerificationRecord, ...]: ...


@dataclass(frozen=True)
class RegisteredEffect:
    owner: str
    adapter_ref: str
    adapter_version: str
    actions: frozenset[str]
    payload_model: type[BaseModel]
    adapter: EffectAdapter
    ownership_validator: object
    target_identity_resolver: object
    purposes: frozenset[str]
    destructive: bool = False
    replacement: bool = False
    coordination_guard: object | None = None

    def validate_effect(self, effect, binding):
        # Must verify exact application-owned entry/resource receipts through an
        # owner implementation. A browser-supplied ownership_ref is not proof.
        self.ownership_validator(effect, binding)

    def target_identity(self, effect, binding):
        # Provider resolves actual profile/resource/owned-entry identity so aliases
        # in different applications cannot obtain separate fences on one target.
        identity = self.target_identity_resolver(effect, binding)
        if not isinstance(identity, str) or not identity:
            raise ValueError("Provider target identity is unavailable")
        return "target-fence:" + hashlib.sha256(identity.encode()).hexdigest()


class ExecutionAuthority(Protocol):
    def approve(self, principal, plan, binding) -> None: ...
    def issue(self, principal, plan, binding, approval, effect_refs) -> ExecutionGrantRef: ...
    def authorize(self, grant, plan, effect, binding, *, mutation: bool) -> None:
        """Recheck current authority.

        mutation=False must authorize the recovery service's current scoped read
        identity independently of an expired/revoked original mutation grant.
        It never extends the original permission to dispatch another effect.
        """
        ...


class OnboardingExecutor:
    def __init__(self, service):
        self.service, self.repository = service, service.repository

    def _record(self, scope, kind, ref, model):
        record = self.repository.get(scope, kind, ref, model)
        if record is None:
            raise invalid("Required operation record is unavailable.", status=409)
        return record

    def _context(self, binding, plan, operation, record, registration, *, mutation=True):
        grant = self._record(binding.scope_ref, "grant", operation.execution_grant_ref, ExecutionGrantRef)
        now = datetime.now(UTC)
        if (grant.approved_plan_ref != plan.ref or grant.approved_plan_digest != plan.plan_digest
                or grant.scope_ref != binding.scope_ref or record.ref not in grant.allowed_effect_refs
                or grant.actor_ref != operation.requested_by_ref
                or mutation and (grant.revocation_status != "current"
                                 or not grant.not_before <= now < grant.expires_at)):
            raise invalid("Execution grant is expired, revoked or mismatched.", "execution_grant_ineligible", 403)
        planned = next(value for value in plan.effects if value.effect_id == record.effect_id)
        fields = ("effect_id", "owner", "adapter_ref", "adapter_version", "action",
                  "target_binding_ref", "dependency_ids", "precondition",
                  "desired_postcondition_digest")
        if (record.operation_ref != operation.ref or record.scope_ref != binding.scope_ref
                or record.ref != "effect:" + operation.ref + ":" + planned.effect_id
                or record.target_epoch != planned.precondition.target_epoch + 1
                or any(getattr(record, field) != getattr(planned, field) for field in fields)):
            raise invalid("Effect changed its approved immutable bindings.", status=409)
        if registration is None or plan.purpose not in registration.purposes:
            raise invalid("Effect adapter does not support this approved purpose.", status=503)
        registration.validate_effect(planned, binding)
        content = self.repository.get_artifact(binding.scope_ref, planned.payload.input_artifact)
        value = registration.payload_model.model_validate(parse_finite_json(content))
        return ExecutionContext(
            binding, plan, operation, record, grant, value,
            assert_current_dispatch_authority=lambda: self._assert_dispatch_authority(
                binding, plan, operation, record, registration, grant, value
            ),
        )

    @staticmethod
    def _checked_actions(actions):
        """Combine identical checks, never weaken conflicting coordination fences."""
        result, keys = [], {}
        for action in actions:
            key = (action.scope_ref, action.kind, action.ref)
            previous = keys.get(key)
            if previous is not None:
                if (isinstance(previous, Check) and isinstance(action, Check)
                        and previous.expected_revision == action.expected_revision):
                    continue
                raise invalid("Coordination checks conflict with dispatch intent.",
                              "coordination_conflict", 409)
            keys[key] = action
            result.append(action)
        if not 1 <= len(result) <= 100:
            raise invalid("Coordination exceeds the atomic transaction limit.",
                          "coordination_limit", 409)
        return tuple(result)

    def _coordination_checks(self, context, registration, *, first_intent=False):
        guard = registration.coordination_guard
        if guard is None:
            return ()
        actions = getattr(guard, "dispatch_actions", None)
        if callable(actions):
            checks = actions(
                context.binding, context.plan, context.operation, context.effect, context.grant,
                first_intent=first_intent,
            )
            validator = getattr(guard, "validate_dispatch_actions", None)
            if not callable(validator):
                raise invalid("Trusted dispatch actions require their closed validator.", status=503)
            checks = validator(
                checks, context.binding, context.plan, context.operation, context.effect, context.grant,
                first_intent=first_intent,
            )
            if first_intent and sum(isinstance(value, Write) for value in checks) != 1:
                raise invalid("Initial coordination requires one exact baseline receipt.", status=503)
            for value in checks:
                if isinstance(value, Check):
                    continue
                if not first_intent or not isinstance(value, Write):
                    raise invalid("Coordination cannot write outside first intent.", status=503)
                if not isinstance(value.value, CoordinationDispatchReceipt):
                    raise invalid("Only a closed dispatch baseline receipt may be written.", status=503)
                receipt = CoordinationDispatchReceipt.model_validate(value.value.model_dump(mode="json"))
                expected_ref = "coordination-dispatch:" + content_digest(
                    (context.operation.ref, context.effect.ref),
                ).removeprefix("sha256:")
                if (
                    value.kind != "coordination-dispatch" or value.expected_revision is not None
                    or value.scope_ref != context.binding.scope_ref or value.ref != expected_ref
                    or receipt.scope_ref != value.scope_ref or receipt.ref != value.ref
                    or receipt.revision != 1 or receipt.receipt_digest != content_digest(receipt.content())
                    or (receipt.operation_ref, receipt.plan_ref, receipt.plan_digest, receipt.effect_ref,
                        receipt.effect_id, receipt.target_epoch, receipt.execution_grant_ref)
                    != (context.operation.ref, context.plan.ref, context.plan.plan_digest,
                        context.effect.ref, context.effect.effect_id, context.effect.target_epoch,
                        context.grant.ref)
                ):
                    raise invalid("Coordination receipt Write changed its exact intent.", status=503)
            return self._checked_actions(checks)
        checks = guard.dispatch_checks(
            context.binding, context.plan, context.operation, context.effect, context.grant,
        )
        if (not isinstance(checks, tuple) or not checks or len(checks) > 95
                or any(not isinstance(check, Check) for check in checks)):
            raise invalid("Trusted coordination returned invalid atomic checks.",
                          "coordination_unavailable", 503)
        return self._checked_actions(checks)

    def _assert_dispatch_authority(
        self, binding, plan, operation, record, registration, grant, payload
    ):
        """Trusted live check for an owner's final outbound boundary."""
        current_operation = self._record(binding.scope_ref, "operation", operation.ref,
                                         OnboardingOperation)
        current_effect = self._record(binding.scope_ref, "effect", record.ref, EffectRecord)
        current_grant = self._record(binding.scope_ref, "grant", grant.ref, ExecutionGrantRef)
        if (current_operation != operation or current_operation.state != "running"
                or current_effect != record or current_effect.state != "dispatching"
                or current_grant != grant):
            raise invalid("Dispatch authority changed during provider preparation.",
                          "dispatch_authority_changed", 403)
        self.service.check_plan(plan, binding, current_operation_ref=operation.ref)
        context = ExecutionContext(binding, plan, operation, record, grant, payload)
        self._authorize(context, mutation=True)
        fence_ref = registration.target_identity(
            next(value for value in plan.effects if value.effect_id == record.effect_id), binding
        )
        fence = self._record(TARGET_SCOPE, "target", fence_ref, TargetFence)
        if (fence.operation_ref != operation.ref or fence.effect_ref != record.ref
                or fence.epoch != record.target_epoch or not fence.unresolved):
            raise invalid("Dispatch target ownership changed during provider preparation.",
                          "dispatch_authority_changed", 403)
        self.repository.transaction(self._checked_actions((
            Check(binding.scope_ref, "operation", operation.ref, operation.revision),
            Check(binding.scope_ref, "effect", record.ref, record.revision),
            Check(binding.scope_ref, "grant", grant.ref, grant.revision),
            Check(TARGET_SCOPE, "target", fence_ref, fence.revision),
            *self._coordination_checks(context, registration),
        )))

    def _authorize(self, context, *, mutation):
        if self.service.authority is None:
            raise invalid("Current execution authority is unavailable.", status=503)
        if mutation:
            current_grant = self._record(context.binding.scope_ref, "grant",
                                         context.grant.ref, ExecutionGrantRef)
            now = datetime.now(UTC)
            if (current_grant != context.grant or current_grant.revocation_status != "current"
                    or not current_grant.not_before <= now < current_grant.expires_at):
                raise invalid("Current mutation grant changed or expired.",
                              "execution_grant_ineligible", 403)
            self.service.check_plan(context.plan, context.binding,
                                    current_operation_ref=context.operation.ref)
        self.service.authority.authorize(
            context.grant, context.plan, context.effect, context.binding, mutation=mutation)

    def _event(self, operation, event_type, reason):
        # The next sequence is protected by the operation revision in the same
        # transaction; duplicate/out-of-order events cannot win independently.
        sequence = operation.revision + 1
        return OperationEvent(
            **header(operation.ref + f":event:{sequence:08d}", operation.scope_ref, WORKER_ACTOR),
            operation_ref=operation.ref, sequence=sequence, event_type=event_type, reason_code=reason,
        )

    def _update_operation(self, operation, *, state, reason, extra=()):
        current = self._record(operation.scope_ref, "operation", operation.ref, OnboardingOperation)
        if current.revision != operation.revision:
            raise invalid("Operation continuation changed.", "continuation_conflict", 409)
        updated = changed(current, WORKER_ACTOR, state=state,
                          failure_code=reason if state in {"failed", "reconciliation_required"} else None)
        event = self._event(current, "operation." + state, reason)
        job = self._record(current.scope_ref, "job", current.job_ref, OnboardingJob)
        if job.operation_ref != current.ref or job.state != current.state:
            raise invalid("Durable job does not own the operation continuation.", status=409)
        updated_job = changed(job, WORKER_ACTOR, state=state)
        self.repository.transaction(self._checked_actions((
            Write(current.scope_ref, "operation", current.ref, updated, current.revision),
            Write(current.scope_ref, "job", job.ref, updated_job, job.revision),
            Write(current.scope_ref, event_kind(current.ref), event.ref, event), *extra,
        )))
        return updated

    def _assert_command(self, operation):
        command = self._record(operation.scope_ref, "command",
                               operation.command_key_ref, CommandResult)
        if (command.action != "onboarding:apply" or command.result_kind != "operation"
                or command.result_ref != operation.ref
                or command.actor_ref != operation.requested_by_ref
                or command.request_digest != operation.command_digest):
            raise invalid("Operation does not own its original durable command.", status=409)
        accepted = self.service.replay_result(command, OnboardingOperation)
        fields = ("scope_ref", "ref", "plan_ref", "plan_digest", "command_digest",
                  "command_key_ref", "requested_by_ref", "execution_grant_ref",
                  "job_ref", "effect_refs", "created_at", "created_by_ref")
        if any(getattr(accepted, field) != getattr(operation, field) for field in fields):
            raise invalid("Operation changed an immutable accepted command binding.", status=409)

    def run(self, scope, operation_ref):
        """Claim a queued operation once; no RUNNING command replay."""
        operation = self._record(scope, "operation", operation_ref, OnboardingOperation)
        self._assert_command(operation)
        if operation.state in {"succeeded", "failed", "cancelled"}:
            return operation
        if operation.state != "queued":
            raise invalid("Started work requires reconciliation, not mutation replay.",
                          "reconciliation_required", 409)
        plan = self._record(scope, "plan", operation.plan_ref, OnboardingPlan)
        binding = self._binding(scope, plan)
        if operation.plan_digest != plan.plan_digest:
            raise invalid("Operation does not own this plan.", status=409)
        self.service.check_plan(plan, binding, current_operation_ref=operation.ref)
        operation = self._update_operation(operation, state="running", reason="claimed_once")
        return self._advance(binding, plan, operation)

    def _binding(self, scope, plan):
        values = self.repository.list(scope, "binding", EnvironmentBinding, limit=2)
        if len(values) != 1:
            raise invalid("Exact application/environment scope must have one binding.", status=409)
        return values[0]

    def continue_approved(self, scope, operation_ref, *, expected_revision):
        """Trusted scheduled continuation, distinct from a human read-reconcile.

        Every still-undispatched effect rechecks the original approved current
        grant, current read set and exact target before it can start.
        """
        operation = self._record(scope, "operation", operation_ref, OnboardingOperation)
        self._assert_command(operation)
        if operation.revision != expected_revision or operation.state != "running":
            raise invalid("Approved continuation is stale or ineligible.", status=409)
        plan = self._record(scope, "plan", operation.plan_ref, OnboardingPlan)
        binding = self._binding(scope, plan)
        self.service.check_plan(plan, binding, current_operation_ref=operation.ref)
        return self._advance(binding, plan, operation)

    def _advance(self, binding, plan, operation):
        remaining = {value.effect_id: value for value in plan.effects}
        while remaining:
            progress = False
            for effect_id, planned in tuple(remaining.items()):
                ref = "effect:" + operation.ref + ":" + effect_id
                existing = self.repository.get(binding.scope_ref, "effect", ref, EffectRecord)
                if existing is not None and existing.state == "verified":
                    remaining.pop(effect_id)
                    progress = True
                    continue
                if any(
                    (dependency := self.repository.get(
                        binding.scope_ref, "effect",
                        "effect:" + operation.ref + ":" + dep, EffectRecord)) is None
                    or dependency.state != "verified" for dep in planned.dependency_ids
                ):
                    continue
                if existing is not None:
                    return self._update_operation(operation, state="reconciliation_required",
                                                  reason="existing_dispatch_not_replayed")
                registration = self.service.adapters[planned.payload.kind]
                if plan.purpose not in registration.purposes:
                    raise invalid("Effect is not valid for this plan purpose.", status=409)
                fence_ref = registration.target_identity(planned, binding)
                fence = self.repository.get(TARGET_SCOPE, "target", fence_ref, TargetFence)
                if fence is not None and (fence.unresolved or fence.operation_ref is not None):
                    return self._update_operation(operation, state="failed", reason="target_conflict")
                current_epoch = 0 if fence is None else fence.epoch
                if current_epoch != planned.precondition.target_epoch:
                    return self._update_operation(operation, state="failed", reason="target_epoch_changed")
                effect = EffectRecord(
                    **header(ref, binding.scope_ref, WORKER_ACTOR), operation_ref=operation.ref,
                    **planned.model_dump(exclude={"payload"}),
                    target_epoch=current_epoch + 1, state="dispatching", dispatch_at=datetime.now(UTC),
                )
                try:
                    context = self._context(binding, plan, operation, effect, registration)
                    self._authorize(context, mutation=True)
                except HTTPException:
                    return self._update_operation(operation, state="failed", reason="current_authority_denied")
                if fence is None:
                    claimed = TargetFence(**header(fence_ref, TARGET_SCOPE, WORKER_ACTOR),
                                          target_binding_ref=planned.target_binding_ref,
                                          epoch=current_epoch + 1, operation_ref=operation.ref,
                                          effect_ref=ref, unresolved=True)
                else:
                    claimed = changed(fence, WORKER_ACTOR, epoch=current_epoch + 1,
                                      operation_ref=operation.ref, effect_ref=ref, unresolved=True)
                # Dispatch intent and target ownership commit before any provider call.
                self.repository.transaction(self._checked_actions((
                    Check(binding.scope_ref, "operation", operation.ref, operation.revision),
                    Write(binding.scope_ref, "effect", ref, effect),
                    Write(TARGET_SCOPE, "target", fence_ref, claimed,
                          None if fence is None else fence.revision),
                    *self._coordination_checks(context, registration, first_intent=True),
                )))
                try:
                    # Durable intent is not permission: recheck after the CAS and
                    # immediately before the external write.
                    self._authorize(context, mutation=True)
                    if registration.coordination_guard is not None:
                        self.repository.transaction(self._coordination_checks(context, registration))
                except HTTPException:
                    cancelled = changed(effect, WORKER_ACTOR, state="cancelled")
                    released = changed(claimed, WORKER_ACTOR, operation_ref=None,
                                       effect_ref=None, unresolved=False)
                    return self._update_operation(
                        operation, state="failed", reason="authority_changed_before_dispatch",
                        extra=(Write(binding.scope_ref, "effect", ref, cancelled, effect.revision),
                               Write(TARGET_SCOPE, "target", fence_ref, released, claimed.revision)),
                    )
                try:
                    result = registration.adapter.start(context)
                except Exception:
                    result = Uncertain("provider_response_unconfirmed")
                operation = self._observe(context, registration, result, fence_ref, claimed)
                if operation.state in {"waiting_provider", "reconciliation_required", "failed"}:
                    return operation
                remaining.pop(effect_id)
                progress = True
            if not progress:
                return self._update_operation(operation, state="failed", reason="dependency_unverified")
        return self._finish(binding, plan, operation)

    def _observe(self, context, registration, result, fence_ref, fence):
        operation, effect = context.operation, context.effect
        if isinstance(result, NonAccepted):
            return self._observe_nonacceptance(context, registration, result, fence_ref)
        if isinstance(result, Failed):
            return self._observe_failure(context, registration, result, fence_ref)
        if isinstance(result, Started):
            external = ExternalOperationRecord(
                **header("external:" + effect.ref, effect.scope_ref, WORKER_ACTOR),
                effect_ref=effect.ref, provider_profile_ref=result.provider_profile_ref,
                external_operation_ref=result.external_operation_ref,
                request_digest=operation.command_digest, poll_policy_ref=result.poll_policy_ref,
            )
            updated = changed(effect, WORKER_ACTOR, state="waiting_provider",
                              provider_operation_ref=external.ref)
            old_external = self.repository.get(effect.scope_ref, "external", external.ref, ExternalOperationRecord)
            if old_external is not None:
                # poll cannot replace an existing provider operation handle.
                if (old_external.external_operation_ref != external.external_operation_ref
                        or old_external.request_digest != external.request_digest):
                    result = Uncertain("external_handle_changed")
                else:
                    external = old_external
            if isinstance(result, Started):
                extra = [Write(effect.scope_ref, "effect", effect.ref, updated, effect.revision)]
                if old_external is None:
                    extra.append(Write(effect.scope_ref, "external", external.ref, external))
                return self._update_operation(operation, state="waiting_provider",
                                              reason="provider_accepted", extra=tuple(extra))
        if not isinstance(result, Completed):
            reason = result.reason_code if isinstance(result, Uncertain) else "invalid_adapter_outcome"
            updated = changed(effect, WORKER_ACTOR, state="uncertain")
            return self._update_operation(operation, state="reconciliation_required", reason=reason,
                                          extra=(Write(effect.scope_ref, "effect", effect.ref,
                                                       updated, effect.revision),))
        applied = changed(effect, WORKER_ACTOR, state="applied", observed_at=datetime.now(UTC))
        self.repository.replace(effect.scope_ref, "effect", effect.ref, applied, effect.revision)
        context = ExecutionContext(context.binding, context.plan, operation, applied,
                                   context.grant, context.provider_payload)
        try:
            self._authorize(context, mutation=False)
            observations = registration.adapter.read_back(context)
            observations = tuple(VerificationRecord.model_validate(value.model_dump(mode="json"))
                                 for value in observations)
            now = datetime.now(UTC)
            required = {check.check_id: check for check in context.plan.verification_requirements
                        if check.required and check.subject_binding_ref == applied.target_binding_ref}
            if not observations:
                raise ValueError("Missing independent verification")
            for observation in observations:
                if (observation.scope_ref != applied.scope_ref
                        or observation.subject_ref != applied.target_binding_ref
                        or observation.subject_digest != applied.desired_postcondition_digest
                        or observation.outcome != "passed"
                        or not applied.dispatch_at <= observation.observed_at <= now < observation.expires_at):
                    raise ValueError("Mismatched or stale provider verification")
                check = required.get(observation.check_id)
                if check and (check.check_version != observation.check_version
                              or check.subject_digest != observation.subject_digest):
                    raise ValueError("Verification differs from the approved requirement")
                # Evidence bytes must exist and match inventory before claiming verification.
                self.repository.get_artifact(applied.scope_ref, observation.evidence_artifact)
            if not required.keys() <= {value.check_id for value in observations}:
                raise ValueError("Required verification is missing")
        except Exception:
            return self._update_operation(operation, state="reconciliation_required",
                                          reason="independent_verification_unavailable")
        verified = changed(applied, WORKER_ACTOR, state="verified",
                           postcondition_digest=applied.desired_postcondition_digest,
                           verification_refs=tuple(value.ref for value in observations))
        current_fence = self._record(TARGET_SCOPE, "target", fence_ref, TargetFence)
        if (current_fence.operation_ref != operation.ref or current_fence.effect_ref != applied.ref
                or current_fence.epoch != applied.target_epoch):
            return self._update_operation(operation, state="reconciliation_required",
                                          reason="target_postcondition_conflict")
        released = changed(current_fence, WORKER_ACTOR, operation_ref=None,
                           effect_ref=None, unresolved=False)
        return self._update_operation(operation, state="running", reason="effect_verified", extra=(
            Write(applied.scope_ref, "effect", applied.ref, verified, applied.revision),
            Write(TARGET_SCOPE, "target", fence_ref, released, current_fence.revision),
            *(Write(applied.scope_ref, "verification", value.ref, value) for value in observations),
        ))

    def _observe_nonacceptance(self, context, registration, result, fence_ref):
        operation, effect, plan = context.operation, context.effect, context.plan
        try:
            self._authorize(context, mutation=False)
            reader = getattr(registration.adapter, "read_back_nonacceptance", None)
            if not callable(reader) or effect.state not in {"uncertain", "applied", "waiting_provider"}:
                raise ValueError("Nonacceptance requires an original dispatched recovery attempt")
            value = reader(context)
            proof = TerminalNonAcceptanceRecord.model_validate(value.model_dump(mode="json"))
            observation = proof.observation
            if plan.subject.kind != "effective-binding-snapshot":
                raise ValueError("Nonacceptance must retain its original effective snapshot")
            snapshot = self._record(effect.scope_ref, "snapshot", plan.subject.snapshot_ref,
                                    EffectiveBindingSnapshot)
            expected = {
                "scope_ref": effect.scope_ref, "operation_ref": operation.ref, "effect_ref": effect.ref,
                "plan_ref": plan.ref, "plan_digest": plan.plan_digest,
                "command_digest": operation.command_digest, "snapshot_ref": snapshot.ref,
                "snapshot_digest": snapshot.snapshot_digest,
                "source_revision": snapshot.source_revision, "sdk_release_ref": snapshot.sdk_release_ref,
                "snapshot_configuration_digest": snapshot.configuration_digest,
                "target_binding_ref": effect.target_binding_ref, "target_epoch": effect.target_epoch,
                "desired_postcondition_digest": effect.desired_postcondition_digest, "owner": effect.owner,
                "adapter_ref": effect.adapter_ref, "adapter_version": effect.adapter_version,
                "reason_code": result.reason_code,
            }
            now = datetime.now(UTC)
            if (proof.scope_ref != effect.scope_ref or proof.revision != 1
                    or snapshot.snapshot_digest != plan.subject.snapshot_digest
                    or any(getattr(observation, key) != value for key, value in expected.items())
                    or not observation.dispatch_quiescent
                    or not observation.accounting_obligations_resolved
                    or not observation.pending_delivery_obligations_preserved
                    or effect.dispatch_at is None
                    or not effect.dispatch_at <= observation.observed_at <= now < observation.expires_at):
                raise ValueError("Nonacceptance is mismatched, unresolved or stale")
            payload_source = getattr(context.provider_payload, "data", {}).get("source_subject_ref")
            if payload_source is not None and observation.source_subject_ref != payload_source:
                raise ValueError("Nonacceptance changed the immutable planned source authority")
            if proof.evidence_artifact.schema_ref != "schema:terminal-nonacceptance-evidence@v1":
                raise ValueError("Nonacceptance cannot borrow provider-failure evidence")
            document = parse_finite_json(self.repository.get_artifact(effect.scope_ref, proof.evidence_artifact))
            if (not isinstance(document, dict) or set(document) != {"observation", "evidence"}
                    or document["observation"] != observation.model_dump(mode="json")
                    or not isinstance(document["evidence"], dict) or not document["evidence"]):
                raise ValueError("Nonacceptance must bind its immutable original evidence")
            status = self._record(effect.scope_ref, "plan-status", "plan-status:" + plan.ref, PlanStatus)
            if (operation.plan_digest != plan.plan_digest
                    or plan.plan_digest != content_digest(plan.content())
                    or operation.effect_refs != tuple("effect:" + operation.ref + ":" + value.effect_id
                                                      for value in plan.effects)
                    or status.plan_ref != plan.ref or status.plan_digest != plan.plan_digest
                    or status.operation_ref != operation.ref or status.state != "applying"):
                raise ValueError("Nonacceptance no longer owns its exact applying plan")
            fence = self._record(TARGET_SCOPE, "target", fence_ref, TargetFence)
            if (fence.operation_ref != operation.ref or fence.effect_ref != effect.ref
                    or fence.epoch != effect.target_epoch
                    or fence.target_binding_ref != effect.target_binding_ref or not fence.unresolved):
                raise ValueError("Nonacceptance no longer owns its exact claimed epoch")
            checks = [Check(effect.scope_ref, "binding", context.binding.ref, context.binding.revision),
                      Check(effect.scope_ref, "snapshot", snapshot.ref, snapshot.revision),
                      Check(effect.scope_ref, "plan", plan.ref, plan.revision),
                      Check(effect.scope_ref, "grant", context.grant.ref, context.grant.revision)]
            for ref in operation.effect_refs:
                if ref != effect.ref:
                    other = self.repository.get(effect.scope_ref, "effect", ref, EffectRecord)
                    if other is not None and other.state != "verified":
                        raise ValueError("Another effect remains unresolved")
                    checks.append(Check(effect.scope_ref, "effect", ref,
                                        None if other is None else other.revision))
            external_writes = ()
            if effect.provider_operation_ref is not None:
                external = self._record(effect.scope_ref, "external", effect.provider_operation_ref,
                                        ExternalOperationRecord)
                if (external.effect_ref != effect.ref or external.request_digest != operation.command_digest
                        or external.external_operation_ref != observation.native_operation_ref
                        or external.terminal_outcome not in {None, "succeeded"}):
                    raise ValueError("Nonacceptance resolved another native handle")
                external_writes = (Write(effect.scope_ref, "external", external.ref,
                                        changed(external, WORKER_ACTOR, terminal_outcome="succeeded"),
                                        external.revision),)
            guard = registration.coordination_guard
            if guard is not None:
                port = getattr(guard, "nonacceptance_checks", None)
                if not callable(port):
                    raise ValueError("Guarded nonacceptance needs independent preservation checks")
                values = port(context.binding, plan, operation, effect, context.grant, proof)
                if not isinstance(values, tuple) or not values or any(not isinstance(v, Check) for v in values):
                    raise ValueError("Nonacceptance preservation is Check-only")
                checks.extend(values)
            self._authorize(context, mutation=False)
            if datetime.now(UTC) >= observation.expires_at:
                raise ValueError("Nonacceptance proof expired during current-authority checks")
            updated = changed(effect, WORKER_ACTOR, state="failed",
                              terminal_disposition="acceptance_not_established",
                              observed_at=observation.observed_at, postcondition_digest=None,
                              verification_refs=(), failure_verification_ref=proof.ref,
                              failure_evidence_artifact=proof.evidence_artifact)
            released = changed(fence, WORKER_ACTOR, operation_ref=None, effect_ref=None, unresolved=False)
            invalidated = changed(status, WORKER_ACTOR, state="invalidated",
                                  invalidated_reason_code="acceptance_not_established")
            extra = self._checked_actions((
                Write(effect.scope_ref, "effect", effect.ref, updated, effect.revision),
                Write(TARGET_SCOPE, "target", fence.ref, released, fence.revision),
                Write(effect.scope_ref, "plan-status", status.ref, invalidated, status.revision),
                Write(effect.scope_ref, "terminal-nonacceptance", proof.ref, proof),
                *external_writes, *checks,
            ))
            if len(extra) > 97:
                raise ValueError("Nonacceptance exceeds its complete atomic action bound")
        except Exception:
            return self._update_operation(operation, state="reconciliation_required",
                                          reason="independent_nonacceptance_resolution_unavailable")
        return self._update_operation(operation, state="failed", reason=result.reason_code, extra=extra)

    def _observe_failure(self, context, registration, result, fence_ref):
        operation, effect, plan = context.operation, context.effect, context.plan
        external = None
        try:
            self._authorize(context, mutation=False)
            reader = getattr(registration.adapter, "read_back_failure", None)
            if not callable(reader):
                raise ValueError("No approved independent failure reader")
            value = reader(context)
            proof = TerminalFailureRecord.model_validate(value.model_dump(mode="json"))
            observation = proof.observation
            expected = {
                "scope_ref": context.binding.scope_ref, "operation_ref": operation.ref,
                "effect_ref": effect.ref, "plan_ref": plan.ref,
                "plan_digest": plan.plan_digest, "command_digest": operation.command_digest,
                "target_binding_ref": effect.target_binding_ref, "target_epoch": effect.target_epoch,
                "desired_postcondition_digest": effect.desired_postcondition_digest,
                "owner": effect.owner, "adapter_ref": registration.adapter_ref,
                "adapter_version": registration.adapter_version, "reason_code": result.reason_code,
            }
            now = datetime.now(UTC)
            if (proof.scope_ref != effect.scope_ref
                    or any(getattr(observation, key) != val for key, val in expected.items())
                    or not observation.owner_obligations_resolved
                    or not observation.accounting_obligations_resolved
                    or effect.dispatch_at is None
                    or not effect.dispatch_at <= observation.observed_at <= now < observation.expires_at):
                raise ValueError("Failure resolution is mismatched, unresolved or stale")
            if effect.provider_operation_ref is not None:
                external = self._record(effect.scope_ref, "external", effect.provider_operation_ref,
                                        ExternalOperationRecord)
                if (external.effect_ref != effect.ref
                        or external.request_digest != operation.command_digest
                        or external.external_operation_ref != observation.native_operation_ref
                        or external.terminal_outcome not in {None, "failed"}):
                    raise ValueError("Failure resolved another native handle")
            if proof.evidence_artifact.schema_ref != "schema:provider-terminal-failure-evidence@v1":
                raise ValueError("Failure evidence requires its distinct owner contract")
            document = parse_finite_json(self.repository.get_artifact(effect.scope_ref, proof.evidence_artifact))
            if (not isinstance(document, dict) or set(document) != {"observation", "evidence"}
                    or document["observation"] != observation.model_dump(mode="json")
                    or not isinstance(document["evidence"], dict) or not document["evidence"]):
                raise ValueError("Failure evidence does not bind its immutable observation")
            status = self._record(effect.scope_ref, "plan-status", "plan-status:" + plan.ref, PlanStatus)
            if (operation.plan_digest != plan.plan_digest
                    or plan.plan_digest != content_digest(plan.content())
                    or operation.effect_refs != tuple("effect:" + operation.ref + ":" + value.effect_id
                                                      for value in plan.effects)
                    or status.plan_ref != plan.ref or status.plan_digest != plan.plan_digest
                    or status.operation_ref != operation.ref or status.state != "applying"):
                raise ValueError("Failure no longer owns its exact plan status")
            other_checks = []
            for ref in operation.effect_refs:
                if ref == effect.ref:
                    continue
                other = self.repository.get(effect.scope_ref, "effect", ref, EffectRecord)
                if other is not None and other.state != "verified":
                    raise ValueError("Another effect still requires owner resolution")
                other_checks.append(Check(effect.scope_ref, "effect", ref,
                                          None if other is None else other.revision))
            # Seven writes (eight with the original native-handle record) and
            # every remaining effect check must fit one transaction.
            if len(other_checks) > (93 if external is None else 92):
                raise ValueError("Failure resolution exceeds its atomic action bound")
            fence = self._record(TARGET_SCOPE, "target", fence_ref, TargetFence)
            if (fence.operation_ref != operation.ref or fence.effect_ref != effect.ref
                    or fence.epoch != effect.target_epoch or not fence.unresolved):
                raise ValueError("Failure no longer owns its target epoch")
            # Read-back is permission for resolution only. Recheck its current
            # owner authority after the independent read, before the atomic CAS.
            self._authorize(context, mutation=False)
        except Exception:
            uncertain = changed(effect, WORKER_ACTOR, state="uncertain")
            return self._update_operation(
                operation, state="reconciliation_required", reason="independent_failure_resolution_unavailable",
                extra=(Write(effect.scope_ref, "effect", effect.ref, uncertain, effect.revision),),
            )
        failed = changed(effect, WORKER_ACTOR, state="failed", observed_at=observation.observed_at,
                         postcondition_digest=None, failure_verification_ref=proof.ref,
                         failure_evidence_artifact=proof.evidence_artifact)
        released = changed(fence, WORKER_ACTOR, operation_ref=None, effect_ref=None, unresolved=False)
        invalidated = changed(status, WORKER_ACTOR, state="invalidated",
                              invalidated_reason_code="provider_terminal_failure")
        external_writes = () if external is None else (
            Write(effect.scope_ref, "external", external.ref,
                  changed(external, WORKER_ACTOR, terminal_outcome="failed"), external.revision),
        )
        return self._update_operation(operation, state="failed", reason=result.reason_code, extra=(
            Write(effect.scope_ref, "effect", effect.ref, failed, effect.revision),
            Write(TARGET_SCOPE, "target", fence_ref, released, fence.revision),
            Write(effect.scope_ref, "plan-status", status.ref, invalidated, status.revision),
            Write(effect.scope_ref, "terminal-failure", proof.ref, proof),
            *external_writes,
            *other_checks,
        ))

    def reconcile(self, scope, operation_ref, *, expected_revision, mode="read_back_only"):
        """Read/poll original handles, never dispatch a previously started write."""
        operation = self._record(scope, "operation", operation_ref, OnboardingOperation)
        self._assert_command(operation)
        if operation.state in {"succeeded", "failed", "cancelled"}:
            return operation
        if operation.revision != expected_revision:
            raise invalid("Stale reconciliation continuation.", "continuation_conflict", 409)
        if operation.state not in {"waiting_provider", "reconciliation_required", "running"}:
            raise invalid("Operation has no eligible reconciliation state.", status=409)
        plan = self._record(scope, "plan", operation.plan_ref, OnboardingPlan)
        binding = self._binding(scope, plan)
        if (plan.expires_at <= datetime.now(UTC) and plan.effects
                and all(self.repository.get(scope, "effect", ref, EffectRecord) is None
                        for ref in operation.effect_refs)):
            # No provider intent exists. Close an expired attempt through the
            # governed reconciliation command; another mutation needs a new
            # plan and approval. Absence checks and the operation CAS fence a
            # concurrently starting worker without manufacturing effect rows.
            status = self._record(scope, "plan-status", "plan-status:" + plan.ref, PlanStatus)
            expected_refs = tuple("effect:" + operation.ref + ":" + value.effect_id
                                  for value in plan.effects)
            if (operation.plan_digest != plan.plan_digest
                    or plan.plan_digest != content_digest(plan.content())
                    or operation.effect_refs != expected_refs
                    or status.plan_ref != plan.ref or status.plan_digest != plan.plan_digest
                    or status.operation_ref != operation.ref or status.state != "applying"):
                raise invalid("Expired operation does not own its exact plan status.", status=409)
            # DynamoDB permits 100 transaction items. Oversized plans retain
            # their reconciliation state rather than losing atomicity.
            if len(expected_refs) <= 96:
                invalidated = changed(status, WORKER_ACTOR, state="invalidated",
                                      invalidated_reason_code="expired_without_dispatch")
                return self._update_operation(
                    operation, state="failed", reason="expired_without_dispatch",
                    extra=(
                        Write(scope, "plan-status", status.ref, invalidated, status.revision),
                        *(Check(scope, "effect", ref) for ref in expected_refs),
                    ),
                )
        for planned in plan.effects:
            effect_ref = "effect:" + operation.ref + ":" + planned.effect_id
            effect = self.repository.get(scope, "effect", effect_ref, EffectRecord)
            if effect is None or effect.state == "verified":
                continue
            registration = self.service.adapters.get(planned.payload.kind)
            context = self._context(binding, plan, operation, effect, registration, mutation=False)
            self._authorize(context, mutation=False)
            fence_ref = registration.target_identity(planned, binding)
            fence = self._record(TARGET_SCOPE, "target", fence_ref, TargetFence)
            if fence.operation_ref != operation.ref or fence.effect_ref != effect.ref or fence.epoch != effect.target_epoch:
                raise invalid("Reconciliation no longer owns the exact target.", status=409)
            if effect.state == "waiting_provider":
                external = self._record(scope, "external", effect.provider_operation_ref, ExternalOperationRecord)
                if external.request_digest != operation.command_digest or external.effect_ref != effect.ref:
                    raise invalid("External operation ownership differs.", status=409)
                result = registration.adapter.poll(context, external)
            else:
                result = registration.adapter.reconcile(context)
            operation = self._observe(context, registration, result, fence_ref, fence)
            if operation.state != "running":
                return operation
        # Reconciliation cannot implicitly authorize undispatched mutations.
        if any(self.repository.get(scope, "effect", ref, EffectRecord) is None
               for ref in operation.effect_refs):
            return self._update_operation(operation, state="reconciliation_required",
                                          reason="new_effect_requires_current_approved_resume")
        return self._finish(binding, plan, operation)

    def _finish(self, binding, plan, operation):
        effects = [self._record(binding.scope_ref, "effect", ref, EffectRecord)
                   for ref in operation.effect_refs]
        if any(value.state != "verified" for value in effects):
            return self._update_operation(operation, state="reconciliation_required",
                                          reason="required_effect_unverified")
        status = self._record(binding.scope_ref, "plan-status", "plan-status:" + plan.ref, PlanStatus)
        if status.operation_ref != operation.ref or status.state != "applying":
            raise invalid("Operation no longer owns this plan status.", status=409)
        completion_checks = []
        guarded = any(self.service.adapters[value.payload.kind].coordination_guard is not None
                      for value in plan.effects)
        try:
            # Ordinary pre-dispatch owner fingerprints include aggregate counters
            # that this verified operation has now changed. Completion has its
            # own exact transition and current-authority protocol.
            self.service.check_plan(
                plan, binding, current_operation_ref=operation.ref,
                require_coordination_authorization=not guarded,
            )
            if guarded:
                grant = self._record(binding.scope_ref, "grant", operation.execution_grant_ref,
                                     ExecutionGrantRef)
                now = datetime.now(UTC)
                if (grant.revocation_status != "current"
                        or not grant.not_before <= now < grant.expires_at):
                    raise invalid("Completion mutation authority is expired or revoked.", status=403)
                if self.service.authority is None:
                    raise invalid("Current completion authority is unavailable.", status=503)
                for effect in effects:
                    # Admission is a write. Recovery read permission alone must
                    # never authorize activation after a human grant is revoked.
                    self.service.authority.authorize(grant, plan, effect, binding, mutation=True)
                for planned in plan.effects:
                    guard = self.service.adapters[planned.payload.kind].coordination_guard
                    if guard is None:
                        continue
                    complete = getattr(guard, "completion_checks", None)
                    if not callable(complete):
                        raise invalid("Trusted coordination completion is unavailable.", status=503)
                    records = tuple(
                        self._record(binding.scope_ref, "verification", ref, VerificationRecord)
                        for effect in effects for ref in effect.verification_refs
                    )
                    checks = complete(binding, plan, operation, tuple(effects), grant, records)
                    if (not isinstance(checks, tuple) or not checks or len(checks) > 95
                            or any(not isinstance(value, Check) for value in checks)):
                        raise invalid("Completion returned invalid atomic checks.", status=503)
                    completion_checks.extend(checks)
        except HTTPException:
            # Read-back resolved every native outcome and released its fence.
            # Expired approval cannot activate traffic; keep the known outcome
            # terminal so fresh reviewed work/retirement is possible.
            invalidated = changed(status, WORKER_ACTOR, state="invalidated",
                                  invalidated_reason_code="final_preconditions_changed")
            return self._update_operation(
                operation, state="failed", reason="verified_effects_require_fresh_plan",
                extra=(Write(binding.scope_ref, "plan-status", status.ref,
                             invalidated, status.revision),),
            )
        # Activation/retirement adapters enforce real boundaries; the persisted
        # admission transition occurs only after their exact independent proof.
        completed = changed(status, WORKER_ACTOR, state="completed")
        extra = [Write(binding.scope_ref, "plan-status", status.ref, completed, status.revision),
                 *completion_checks]
        if plan.purpose in {"activation", "retirement"}:
            admission = self._record(binding.scope_ref, "admission", binding.admission_ref, ApplicationAdmission)
            if not effects:
                raise invalid("Admission needs actual verified boundary effects.", status=409)
            updated = changed(admission, WORKER_ACTOR,
                              state="active" if plan.purpose == "activation" else "retired",
                              activation_plan_ref=plan.ref, activation_plan_digest=plan.plan_digest,
                              verification_refs=tuple(ref for value in effects for ref in value.verification_refs),
                              observed_generation=binding.desired_generation,
                              last_transition_reason="verified_" + plan.purpose)
            extra.append(Write(binding.scope_ref, "admission", admission.ref, updated, admission.revision))
        return self._update_operation(operation, state="succeeded", reason="required_effects_verified",
                                      extra=tuple(extra))
