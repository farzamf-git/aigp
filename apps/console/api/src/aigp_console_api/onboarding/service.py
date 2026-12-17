"""Scoped lifecycle commands and durable acceptance; provider writes live in adapters."""

from __future__ import annotations

import hashlib
import json
import os
import secrets
from datetime import UTC, datetime, timedelta
from uuid import uuid4

from fastapi import HTTPException

from aigp_console_api.demo_mode import separation_of_duties_waiver
from aigp_console_api.onboarding.workflow_windows import ORDINARY_WORKFLOW_WINDOW_SECONDS
from aigp_console_api.onboarding_contracts import (
    AllocationPolicy,
    ApplicationAdmission,
    ApplicationRegistration,
    ApplicationWorkspaceMetadata,
    ArtifactInventory,
    ArtifactRef,
    CommandResult,
    DispatchOutbox,
    EffectiveBindingSnapshot,
    EffectRecord,
    EnvironmentBinding,
    ExecutionGrantRef,
    LifecycleCondition,
    OnboardingApproval,
    OnboardingDraft,
    OnboardingJob,
    OnboardingOperation,
    OnboardingPlan,
    OperationEvent,
    PlanPreview,
    PlanStatus,
    ReadSetSubject,
    ReconciliationOutbox,
    RetirementReadiness,
    ScopeBindingIndex,
    ServiceProjection,
    VerificationRecord,
    canonical_bytes,
    changed,
    content_digest,
)
from aigp_console_api.onboarding_repository import ScopedCursor, Write, repository_from_environment

INDEX_SCOPE = "onboarding-index:application-environment"


def actor(principal):
    """Return the actor reference for a principal: provider and subject key."""
    return f"principal:{principal.identity.identity_provider}:{principal.identity.subject_key}"


def header(ref, scope, by, *, now=None):
    """Return the ModelHeader fields for a new record created now by the given actor."""
    now = now or datetime.now(UTC)
    return dict(ref=ref, scope_ref=scope, created_at=now, updated_at=now,
                created_by_ref=by, updated_by_ref=by)


def new_ref(kind):
    """Return a new random reference of the given kind."""
    return f"{kind}:{uuid4()}"


def event_kind(operation_ref):
    """Return the storage kind that holds one operation's events."""
    return "events-" + hashlib.sha256(operation_ref.encode()).hexdigest()[:32]


def binding_key(application_ref, environment):
    """Return the index key for an application environment's binding."""
    return "binding-index:" + hashlib.sha256(canonical_bytes([application_ref, environment])).hexdigest()


def invalid(message, code="onboarding_invalid", status=422):
    """Return a non-retriable HTTPException with the onboarding error body."""
    return HTTPException(status, {"code": code, "message": message, "retriable": False,
                                  "owning_capability": "onboarding"})


class OnboardingService:
    """Scoped onboarding commands and reads: drafts, plans, approvals, operations and reconciliation."""
    def __init__(
        self, repository, *, console_state=None, policies=(), validator=None,
        planners=None, adapters=None, authority=None, read_set_resolver=None,
        dispatcher=None, cursor_key=None,
    ):
        self.repository, self.console_state = repository, console_state
        self.policies = tuple(policies)
        self.validator = validator
        self.planners = dict(planners or {})
        self.adapters = dict(adapters or {})
        self.authority = authority
        self.read_set_resolver = read_set_resolver
        # An owner may recognize its exact, recorded transition within the
        # current operation. Historical resolvers retain their two-argument ABI.
        self.read_set_transition_resolver = None
        self.dispatcher = dispatcher
        self.cursors = ScopedCursor(cursor_key or secrets.token_bytes(32))

    def resolve_scope(self, application_ref, environment, principal, *, action="onboarding:read"):
        # The private exact-key resolver is not a user list or an authority source.
        """Return the application environment's binding after checking the principal may act on it."""
        ref = binding_key(application_ref, environment)
        index = self.repository.get(INDEX_SCOPE, "binding-index", ref, ScopeBindingIndex)
        if index is None:
            raise invalid("Application environment is unavailable.", "resource_unavailable", 404)
        principal.require(action, index.binding_scope_ref)
        binding = self.repository.get(index.binding_scope_ref, "binding",
                                      index.environment_binding_ref, EnvironmentBinding)
        if (binding is None or binding.application_ref != application_ref
                or binding.environment != environment):
            raise invalid("Application environment is unavailable.", "resource_unavailable", 404)
        if (binding.security_domain_ref is not None
                and binding.security_domain_ref != principal.identity.security_domain_id):
            raise invalid("Application security domain is not permitted.", "action_denied", 403)
        return binding

    def record(self, binding, kind, ref, model):
        """Read a record from the binding's scope; refuse when it is absent."""
        record = self.repository.get(binding.scope_ref, kind, ref, model)
        if record is None:
            raise invalid("Record is unavailable in this application environment.",
                          "resource_unavailable", 404)
        return record

    def _command_identity(self, scope, action, principal, key, envelope):
        if (not isinstance(key, str) or not 1 <= len(key) <= 128
                or any(ord(c) < 32 or ord(c) > 126 for c in key)):
            raise invalid("Idempotency-Key must be 1 to 128 printable ASCII characters.")
        by = actor(principal)
        ref = "command:" + hashlib.sha256(canonical_bytes([scope, action, by, key])).hexdigest()
        digest = content_digest(dict(scope=scope, action=action, actor=by,
                                     command=envelope.model_dump(mode="json")))
        return ref, digest

    def _existing(self, scope, action, principal, key, envelope):
        ref, digest = self._command_identity(scope, action, principal, key, envelope)
        old = self.repository.get(scope, "command", ref, CommandResult)
        if old is not None and old.request_digest != digest:
            raise invalid("Idempotency key belongs to different command content.", "idempotency_conflict", 409)
        return old, ref, digest

    def _commit(self, scope, action, principal, key, envelope, writes, result_kind, result,
                *, result_ref=None):
        old, ref, digest = self._existing(scope, action, principal, key, envelope)
        if old is not None:
            raise invalid("Concurrent command completed; retry the identical command.", "command_race", 409)
        response_bytes = canonical_bytes(result)
        result_json, result_artifact = response_bytes.decode(), None
        if len(response_bytes) > 32 * 1024:
            result_artifact = ArtifactRef(
                artifact_ref=new_ref("command-response"), digest=content_digest(result),
                media_type="application/json", size_bytes=len(response_bytes),
                schema_ref="schema:onboarding-command-response", publisher_ref="service:aigp-onboarding",
            )
            self.repository.put_artifact(scope, result_artifact, response_bytes)
            result_json = None
        command = CommandResult(**header(ref, scope, actor(principal)), action=action,
                                actor_ref=actor(principal), request_digest=digest,
                                result_kind=result_kind, result_ref=result_ref or result.ref,
                                result_json=result_json, result_artifact=result_artifact)
        self.repository.transaction((*writes, Write(scope, "command", ref, command)))
        return result

    def replay_result(self, command, model):
        """Return a stored command result, from inline JSON or its artifact."""
        content = (command.result_json.encode() if command.result_json is not None
                   else self.repository.get_artifact(command.scope_ref, command.result_artifact))
        if model is dict:
            from pydantic import TypeAdapter

            return TypeAdapter(dict).validate_json(content)
        return model.model_validate_json(content)

    @staticmethod
    def _create(envelope):
        if envelope.expected_revision != 0 or envelope.subject_ref is not None:
            raise invalid("Create commands require expected_revision 0 and no subject_ref.")

    @staticmethod
    def _expected(envelope, record):
        if envelope.subject_ref != record.ref or envelope.expected_revision != record.revision:
            raise invalid("The subject or revision changed. Reload before continuing.", "revision_conflict", 409)

    def allocate(self, principal, key, envelope):
        """Register an application and allocate its services and environments."""
        self._create(envelope)
        payload = envelope.payload
        scope = payload.organisation_ref
        principal.require("onboarding:allocate", scope)
        if payload.security_domain_ref != principal.identity.security_domain_id:
            raise invalid("Allocation security domain is not permitted.", "action_denied", 403)
        old, _, _ = self._existing(scope, "onboarding:allocate", principal, key, envelope)
        if old:
            return self.replay_result(old, ApplicationRegistration)
        policies = []
        if len(set(payload.environment_refs)) != len(payload.environment_refs):
            raise invalid("Environment references must be unique.")
        selected = set(payload.allocation_policy_refs)
        if selected and len(selected) != len(payload.environment_refs):
            raise invalid("Select exactly one approved allocation policy for every environment.")
        for environment in payload.environment_refs:
            choices = tuple(value for value in self.policies
                            if value.organisation_ref == scope and value.environment == environment
                            and value.security_domain_ref == principal.identity.security_domain_id)
            if not choices:
                raise invalid("An approved allocation policy is required for every environment.",
                              "allocation_policy_unavailable", 503)
            matching = tuple(policy for policy in choices
                             if payload.owner_ref in policy.permitted_owner_refs
                             and payload.source_repository_ref in policy.permitted_repository_refs
                             and payload.data_classification_ref in policy.permitted_data_classification_refs
                             and payload.security_domain_ref == policy.security_domain_ref
                             and (not selected or policy.policy_ref in selected))
            if not matching:
                raise invalid("Allocation does not match the approved ownership/source/domain policy.",
                              "allocation_policy_denied", 403)
            if len(matching) != 1:
                raise invalid("Select one exact approved allocation policy for this environment.",
                              "allocation_policy_ambiguous", 422)
            policy = matching[0]
            policies.append(policy)
        if selected and selected != {policy.policy_ref for policy in policies}:
            raise invalid("Selected policies do not match the requested environment set.")
        fixed_refs = {p.application_ref for p in policies if p.application_ref}
        if len(fixed_refs) > 1:
            raise invalid("Approved environment policies disagree on application ownership.", status=503)
        application_ref = next(iter(fixed_refs)) if fixed_refs else new_ref("application")
        by = actor(principal)
        registration = ApplicationRegistration(
            **header(application_ref, scope, by), application_ref=application_ref,
            **payload.model_dump(exclude={"allocation_policy_refs"}),
        )
        writes = [Write(scope, "application", application_ref, registration)]
        binding_scopes = set()
        for policy in policies:
            binding_scope = policy.scope_ref or new_ref("onboarding-scope")
            if binding_scope in binding_scopes:
                raise invalid("Allocation policies must assign a distinct application/environment scope.",
                              "allocation_scope_conflict", 409)
            binding_scopes.add(binding_scope)
            existing, _ = self.repository.page(binding_scope, "binding", EnvironmentBinding, limit=1)
            if existing:
                raise invalid("The approved allocation scope is already owned.",
                              "allocation_scope_conflict", 409)
            # One deterministic create-only binding key is the atomic ownership
            # claim for a composite scope. Different org/app aliases cannot race
            # into two independently granted bindings in the same partition.
            ref = "environment-binding:" + hashlib.sha256(binding_scope.encode()).hexdigest()
            admission_ref = new_ref("admission")
            binding = EnvironmentBinding(
                **header(ref, binding_scope, by), application_ref=application_ref,
                environment=policy.environment, environment_policy_ref=policy.policy_ref,
                security_domain_ref=policy.security_domain_ref,
                platform_baseline_ref=policy.platform_baseline_ref,
                platform_baseline_version=policy.platform_baseline_version,
                platform_baseline_digest=policy.platform_baseline_digest,
                application_baseline_ref=policy.platform_baseline_ref,
                application_baseline_version=policy.platform_baseline_version,
                application_baseline_digest=policy.platform_baseline_digest,
                source_policy_ref=policy.source_policy_ref, admission_ref=admission_ref,
                workspace_metadata=ApplicationWorkspaceMetadata(
                    application_ref=registration.application_ref,
                    environment=policy.environment, scope_ref=binding_scope,
                    display_name=registration.display_name, use_case_ref=registration.use_case_ref,
                    owner_ref=registration.owner_ref,
                ),
            )
            admission = ApplicationAdmission(
                **header(admission_ref, binding_scope, by), application_ref=application_ref,
                environment=policy.environment, policy_ref=policy.policy_ref,
                last_transition_reason="allocation_quarantined",
            )
            index_ref = binding_key(application_ref, policy.environment)
            index = ScopeBindingIndex(
                **header(index_ref, INDEX_SCOPE, by), application_ref=application_ref,
                environment=policy.environment, environment_binding_ref=ref,
                binding_scope_ref=binding_scope,
            )
            writes.extend((Write(binding_scope, "binding", ref, binding),
                           Write(binding_scope, "admission", admission_ref, admission),
                           Write(INDEX_SCOPE, "binding-index", index_ref, index)))
        return self._commit(scope, "onboarding:allocate", principal, key, envelope,
                            tuple(writes), "application", registration)

    def extend_environments(self, application_ref, principal, key, envelope):
        """Add environments to an allocated application."""
        from aigp_console_api.onboarding.environment_extension import extend_environments

        return extend_environments(self, application_ref, principal, key, envelope)

    def applications(self, principal, scope, *, limit=25, cursor=None):
        """Return one page of applications in a scope."""
        principal.require("onboarding:read", scope)
        if type(limit) is not int or not 1 <= limit <= 100:
            raise invalid("Page size must be between 1 and 100.")
        domain = principal.identity.security_domain_id
        query_digest = content_digest({"kind": "application", "limit": limit, "security_domain": domain})
        after = None if cursor is None else self.cursors.decode(
            cursor, scope=scope, kind="application", filter_digest=query_digest)
        # An organisation grant authorizes only the caller's domain directory.
        # Look ahead for an actual visible row before emitting a continuation;
        # hidden records cannot create observable counts or empty cursor pages.
        visible, examined = [], 0
        while True:
            rows, next_ref = self.repository.page(scope, "application", ApplicationRegistration,
                                                  limit=100, after=after)
            examined += len(rows)
            for row in rows:
                if row.security_domain_ref == domain:
                    visible.append(row)
                    if len(visible) > limit:
                        return {"items": visible[:limit], "next_cursor": self.cursors.encode(
                            scope=scope, kind="application", filter_digest=query_digest,
                            after=visible[limit - 1].ref)}
            if next_ref is None:
                return {"items": visible, "next_cursor": None}
            if examined >= 10_000:
                raise invalid("The authorized directory projection is temporarily unavailable.",
                              "directory_projection_unavailable", 503)
            after = next_ref

    def page(self, principal, scope, kind, model, *, limit=25, cursor=None):
        """Return one page of records of a kind in a scope."""
        principal.require("onboarding:read", scope)
        query_digest = content_digest({"kind": kind, "limit": limit})
        after = None if cursor is None else self.cursors.decode(
            cursor, scope=scope, kind=kind, filter_digest=query_digest)
        records, next_ref = self.repository.page(scope, kind, model, limit=limit, after=after)
        return dict(items=records, next_cursor=None if next_ref is None else self.cursors.encode(
            scope=scope, kind=kind, filter_digest=query_digest, after=next_ref))

    def summary(self, binding):
        """Return the binding summary: admission, conditions and evidence class."""
        admission = self.record(binding, "admission", binding.admission_ref, ApplicationAdmission)
        now = datetime.now(UTC)
        proofs = tuple(self.repository.get(binding.scope_ref, "verification", ref, VerificationRecord)
                       for ref in admission.verification_refs)
        observed, valid_until = None, None
        status, reason, transition = "False", "admission_" + admission.state, admission.updated_at
        if admission.state == "active":
            status, reason = "Unknown", "activation_evidence_unavailable"
            if admission.observed_generation != binding.desired_generation:
                reason, transition = "desired_generation_unobserved", binding.updated_at
            elif proofs and all(proof is not None for proof in proofs):
                observed = min(proof.observed_at for proof in proofs)
                valid_until = min(proof.expires_at for proof in proofs)
                if any(proof.outcome != "passed" for proof in proofs):
                    reason = "activation_evidence_not_passed"
                elif observed > now:
                    reason = "activation_evidence_not_current"
                elif valid_until <= now:
                    reason, transition = "activation_evidence_stale", valid_until
                else:
                    status, reason = "True", "current_activation_verified"
        condition = LifecycleCondition(
            type="OrdinaryTrafficVerified", status=status,
            observed_generation=admission.observed_generation,
            last_transition_time=transition, reason_code=reason,
            observed_at=observed, valid_until=valid_until,
        )
        return dict(binding=binding, admission=admission,
                    conditions=(condition,), evidence_class="configured",
                    ordinary_traffic_verified=status == "True")

    def replace_binding_intent(self, binding, *, actor_ref, changes):
        """Trusted owner port: revision fences writes, generation tracks intent.

        Public descriptors do not set revisions, generations or observed status.
        Allocation/baseline owners call this after their own current authorization.
        """
        desired_fields = {
            "environment_policy_ref", "platform_baseline_ref", "platform_baseline_version",
            "platform_baseline_digest", "application_baseline_ref", "application_baseline_version",
            "application_baseline_digest", "service_allocations", "source_policy_ref",
        }
        if not changes or set(changes) - desired_fields:
            raise invalid("Binding intent accepts only registered owner configuration fields.")
        candidate = EnvironmentBinding.model_validate({
            **binding.model_dump(mode="json"), **changes,
        })
        if all(getattr(candidate, field) == getattr(binding, field) for field in desired_fields):
            return binding
        updated = changed(candidate, actor_ref, desired_generation=binding.desired_generation + 1)
        self.repository.replace(binding.scope_ref, "binding", binding.ref, updated, binding.revision)
        return updated

    def create_draft(self, binding, principal, key, envelope):
        """Create an onboarding draft for the binding."""
        self._create(envelope)
        principal.require("onboarding:draft", binding.scope_ref)
        old, _, _ = self._existing(binding.scope_ref, "onboarding:draft:create", principal, key, envelope)
        if old:
            return self.replay_result(old, OnboardingDraft)
        from aigp_console_api.control_configuration import OWNER_SCHEMAS
        if any(capability not in OWNER_SCHEMAS for capability in envelope.payload.selected_capability_ids):
            raise invalid("An unregistered capability was selected.")
        draft = OnboardingDraft(**header(new_ref("draft"), binding.scope_ref, actor(principal)),
                                application_ref=binding.application_ref, environment=binding.environment,
                                values=envelope.payload)
        return self._commit(binding.scope_ref, "onboarding:draft:create", principal, key, envelope,
                            (Write(binding.scope_ref, "draft", draft.ref, draft),), "draft", draft)

    def update_draft(self, binding, ref, principal, key, envelope):
        """Update a draft at its expected revision."""
        principal.require("onboarding:draft", binding.scope_ref)
        old, _, _ = self._existing(binding.scope_ref, "onboarding:draft:update", principal, key, envelope)
        if old:
            return self.replay_result(old, OnboardingDraft)
        draft = self.record(binding, "draft", ref, OnboardingDraft)
        self._expected(envelope, draft)
        updated = changed(draft, actor(principal), values=envelope.payload.model_dump(mode="json"),
                          draft_state="editing", validation_ref=None)
        return self._commit(binding.scope_ref, "onboarding:draft:update", principal, key, envelope,
                            (Write(binding.scope_ref, "draft", ref, updated, draft.revision),), "draft", updated)

    def validate_draft(self, binding, ref, principal, key, envelope):
        """Validate a draft and record the result."""
        principal.require("onboarding:validate", binding.scope_ref)
        old, _, _ = self._existing(binding.scope_ref, "onboarding:validate", principal, key, envelope)
        if old:
            return self.replay_result(old, EffectiveBindingSnapshot)
        draft = self.record(binding, "draft", ref, OnboardingDraft)
        self._expected(envelope, draft)
        if self.validator is None:
            raise invalid("A trusted source/configuration compiler is required.",
                          "compiler_unavailable", 503)
        snapshot = self.validator(draft, binding, principal, envelope.payload)
        snapshot = EffectiveBindingSnapshot.model_validate(snapshot.model_dump(mode="json"))
        if (snapshot.scope_ref != binding.scope_ref or snapshot.draft_ref != draft.ref
                or snapshot.draft_revision != draft.revision
                or snapshot.source_revision != draft.values.source_revision
                or snapshot.sdk_release_ref != draft.values.sdk_release_ref):
            raise invalid("Compiler returned a mismatched effective subject.", status=409)
        self.assert_read_set(binding, snapshot.read_set)
        updated = changed(draft, actor(principal), draft_state="validated", validation_ref=snapshot.ref)
        return self._commit(binding.scope_ref, "onboarding:validate", principal, key, envelope,
                            (Write(binding.scope_ref, "snapshot", snapshot.ref, snapshot),
                             Write(binding.scope_ref, "draft", ref, updated, draft.revision)),
                            "snapshot", snapshot)

    def assert_read_set(self, binding, read_set, *, current_operation_ref=None, current_plan_ref=None):
        """Refuse a plan whose read-set subjects are stale, future-dated or changed."""
        now = datetime.now(UTC)
        for subject in read_set:
            if subject.observed_at > now or (subject.expires_at and subject.expires_at <= now):
                raise invalid("Required planning evidence is stale.", "stale_read_set", 409)
            if subject.subject_kind == "environment-binding":
                if subject.subject_ref != binding.ref:
                    raise invalid("Planning evidence names a different environment binding.",
                                  "read_set_scope_mismatch", 409)
                current = self.record(binding, "binding", binding.ref, EnvironmentBinding)
            elif self.read_set_resolver is not None:
                current = self.read_set_resolver(binding, subject)
            else:
                raise invalid("A trusted resolver is required for this planning precondition.",
                              "read_set_resolver_unavailable", 503)
            if (subject.subject_kind != "environment-binding"
                    and current_operation_ref is not None
                    and current_plan_ref is not None
                    and self.read_set_transition_resolver is not None):
                transitioned = self.read_set_transition_resolver(
                    binding, subject, current_operation_ref, current_plan_ref)
                if transitioned is not None:
                    current = transitioned
            if current is None:
                raise invalid("A required planning subject is unavailable.", status=409)
            revision = getattr(current, "revision", None)
            digest = getattr(current, "digest", None)
            provider_version = getattr(current, "provider_version", None)
            if (subject.logical_revision is not None and revision != subject.logical_revision
                    or subject.digest is not None and digest != subject.digest
                    or subject.provider_version is not None and provider_version != subject.provider_version):
                raise invalid("A planning subject changed; prepare a fresh plan.", "read_set_conflict", 409)
            if subject.unsupported_precondition_policy_ref and self.read_set_resolver is None:
                raise invalid("Unsupported provider precondition requires explicit reconciliation policy.", status=503)

    def create_plan(self, binding, principal, key, envelope, *, required_purpose=None):
        """Create a digest-bound plan from a validated draft or subject."""
        self._create(envelope)
        principal.require("onboarding:plan", binding.scope_ref)
        payload = envelope.payload
        if required_purpose and payload.purpose != required_purpose:
            raise invalid("Plan purpose does not match this route.")
        if payload.purpose == "retirement":
            principal.require("onboarding:retire-plan", binding.scope_ref)
        action = "onboarding:plan:" + payload.purpose
        old, _, _ = self._existing(binding.scope_ref, action, principal, key, envelope)
        if old:
            replay = self.replay_result(old, dict)
            replay["plan"] = OnboardingPlan.model_validate(replay["plan"])
            replay["status"] = PlanStatus.model_validate(replay["status"])
            return replay
        planner = self.planners.get(payload.purpose)
        if planner is None:
            raise invalid("An approved planner is required for this effect purpose.",
                          "planner_unavailable", 503)
        if payload.subject.kind == "effective-binding-snapshot":
            snapshot = self.record(binding, "snapshot", payload.subject.snapshot_ref, EffectiveBindingSnapshot)
            if snapshot.snapshot_digest != payload.subject.snapshot_digest:
                raise invalid("Effective binding snapshot digest changed.", status=409)
        elif payload.subject.kind == "retirement-subject":
            if (payload.subject.environment_binding_ref != binding.ref
                    or payload.subject.environment_binding_revision != binding.revision):
                raise invalid("Retirement binding changed.", status=409)
        elif payload.subject.kind == "runtime-routing-input":
            inventory = self.record(binding, "artifact", payload.subject.input_artifact.artifact_ref, ArtifactInventory)
            if inventory.artifact != payload.subject.input_artifact:
                raise invalid("Runtime routing input differs from its authorized artifact inventory.", status=409)
            self.repository.get_artifact(binding.scope_ref, inventory.artifact)
        preview = PlanPreview.model_validate(planner(payload, binding, principal).model_dump(mode="json"))
        if not any(subject.subject_kind == "environment-binding" for subject in preview.read_set):
            preview = PlanPreview.model_validate({
                **preview.model_dump(mode="json"),
                "read_set": (*preview.read_set, ReadSetSubject(
                    subject_ref=binding.ref, subject_kind="environment-binding",
                    logical_revision=binding.revision, observed_at=datetime.now(UTC),
                    invalidation_rule_ref="rule:exact-environment-binding-revision",
                )),
            })
        self.assert_read_set(binding, preview.read_set)
        by, ref, now = actor(principal), new_ref("plan"), datetime.now(UTC)
        values = dict(**header(ref, binding.scope_ref, by, now=now), purpose=payload.purpose,
                      subject=payload.subject, **preview.model_dump(),
                      allow_removals=payload.allow_removals,
                      allow_replacements=payload.allow_replacements,
                      expires_at=now + timedelta(seconds=ORDINARY_WORKFLOW_WINDOW_SECONDS),
                      issuer_ref="issuer:aigp-console-onboarding")
        provisional = OnboardingPlan(**values, plan_digest="sha256:" + "0" * 64)
        plan = OnboardingPlan.model_validate({
            **provisional.model_dump(mode="json"), "plan_digest": content_digest(provisional.content()),
        })
        self.check_plan(plan, binding, principal, require_coordination_authorization=False)
        status = PlanStatus(**header("plan-status:" + ref, binding.scope_ref, by),
                            plan_ref=ref, plan_digest=plan.plan_digest)
        projection = dict(plan=plan, status=status, status_revision=status.revision,
                          eligibility=status.state)
        return self._commit(binding.scope_ref, action, principal, key, envelope,
                     (Write(binding.scope_ref, "plan", ref, plan),
                      Write(binding.scope_ref, "plan-status", status.ref, status)),
                     "plan", projection, result_ref=plan.ref)

    def check_plan(self, plan, binding, principal=None, *, current_operation_ref=None,
                   require_coordination_authorization=True):
        """Refuse a plan whose binding, read set or authorization no longer holds."""
        current_binding = self.record(binding, "binding", binding.ref, EnvironmentBinding)
        if current_binding != binding:
            raise invalid("Desired environment binding changed; reload before planning or execution.",
                          "read_set_conflict", 409)
        if (plan.scope_ref != binding.scope_ref or plan.plan_digest != content_digest(plan.content())
                or (plan.issuer_ref == "issuer:aigp-console-onboarding"
                    and not 0 < (plan.expires_at - plan.created_at).total_seconds()
                    <= ORDINARY_WORKFLOW_WINDOW_SECONDS)
                or plan.expires_at <= datetime.now(UTC)):
            raise invalid("Plan is expired or its canonical digest is invalid.", "plan_ineligible", 409)
        self.assert_read_set(binding, plan.read_set, current_operation_ref=current_operation_ref,
                             current_plan_ref=plan.ref)
        if not any(subject.subject_kind == "environment-binding" for subject in plan.read_set):
            raise invalid("Plan lacks its exact environment binding fence.", status=409)
        if plan.purpose == "retirement":
            self.check_retirement_readiness(plan.subject, binding, plan_ref=plan.ref,
                                            current_operation_ref=current_operation_ref)
        if plan.purpose == "runtime_routing":
            inventory = self.record(binding, "artifact", plan.subject.input_artifact.artifact_ref, ArtifactInventory)
            if inventory.artifact != plan.subject.input_artifact:
                raise invalid("Runtime routing input differs from its authorized artifact inventory.", status=409)
            self.repository.get_artifact(binding.scope_ref, inventory.artifact)
            if not any(subject.subject_kind == "runtime-binding"
                       and subject.subject_ref == plan.subject.runtime_binding_ref
                       for subject in plan.read_set):
                raise invalid("Runtime routing plan lacks its exact runtime binding fence.", status=409)
        for effect in plan.effects:
            registration = self.adapters.get(effect.payload.kind)
            if registration is None:
                raise invalid("A required effect adapter is not configured.", "effect_adapter_unavailable", 503)
            if (registration.adapter_ref != effect.adapter_ref
                    or registration.adapter_version != effect.adapter_version
                    or registration.owner != effect.owner
                    or effect.action not in registration.actions):
                raise invalid("Effect does not match its trusted adapter registration.", status=409)
            registration.validate_effect(effect, binding)
            if registration.coordination_guard is not None:
                registration.coordination_guard.check_plan(
                    binding, plan, effect,
                    require_authorization=require_coordination_authorization,
                )
            if registration.destructive and not plan.allow_removals:
                raise invalid("Destructive effects require explicit removal approval.", status=409)
            if registration.replacement and not plan.allow_replacements:
                raise invalid("Replacement effects require explicit replacement approval.", status=409)
            if principal is not None:
                for action in effect.precondition.required_grant_actions:
                    principal.require(action, binding.scope_ref)

    def check_retirement_readiness(self, subject, binding, *, plan_ref=None,
                                   current_operation_ref=None):
        """Deletion stays fenced until drain, financial and retention proofs exist."""
        if subject.readiness_ref is None:
            raise invalid("Independent retirement finalization evidence is required.",
                          "retirement_readiness_unavailable", 409)
        readiness = self.record(binding, "retirement-readiness", subject.readiness_ref,
                                RetirementReadiness)
        if (readiness.environment_binding_ref != binding.ref
                or readiness.environment_binding_revision != binding.revision
                or readiness.desired_generation != binding.desired_generation
                or readiness.owned_inventory_digest != subject.owned_inventory.digest):
            raise invalid("Retirement ownership or desired binding changed.",
                          "retirement_readiness_stale", 409)
        self.repository.get_artifact(binding.scope_ref, subject.owned_inventory)
        checks = {
            "workflow-drain": readiness.workflow_drain_verification_ref,
            "human-work-drain": readiness.human_work_verification_ref,
            "financial-reconciliation": readiness.financial_reconciliation_verification_ref,
            "retention-policy": readiness.retention_verification_ref,
            "owned-inventory": readiness.owned_inventory_verification_ref,
        }
        now = datetime.now(UTC)
        for check_id, ref in checks.items():
            proof = self.record(binding, "verification", ref, VerificationRecord)
            if (proof.check_id != check_id or proof.subject_ref != binding.ref
                    or proof.subject_digest != subject.owned_inventory.digest
                    or proof.outcome != "passed"
                    or not proof.observed_at <= now < proof.expires_at):
                raise invalid("Retirement has unresolved drain, finance or retention obligations.",
                              "retirement_finalization_blocked", 409)
            self.repository.get_artifact(binding.scope_ref, proof.evidence_artifact)
        # Browser-supplied inventory cannot omit outstanding scoped work. Query
        # the authoritative application partition, never a global table scan.
        operations, after = [], None
        while True:
            page, after = self.repository.page(binding.scope_ref, "operation",
                                                OnboardingOperation, limit=100, after=after)
            operations.extend(page)
            if len(operations) > 10_000:
                raise invalid("Retirement inventory requires owner reconciliation.",
                              "retirement_inventory_limit", 409)
            if after is None:
                break
        for operation in operations:
            if operation.ref == current_operation_ref:
                if operation.plan_ref != plan_ref:
                    raise invalid("Retirement continuation does not own this plan.", status=409)
                continue
            if operation.state not in {"succeeded", "failed", "cancelled"}:
                raise invalid("Retirement cannot prune unresolved operations.",
                              "retirement_outstanding_operation", 409)
            unresolved = tuple(self.repository.get(binding.scope_ref, "effect", effect_ref,
                                                   EffectRecord)
                               for effect_ref in operation.effect_refs)
            if any(effect is not None and effect.state in {
                "dispatching", "waiting_provider", "uncertain", "applied",
            } for effect in unresolved):
                raise invalid("Retirement cannot prune targets with uncertain effects.",
                              "retirement_uncertain_effect", 409)

    def plan_projection(self, binding, ref):
        """Return the plan, its status and eligibility."""
        plan = self.record(binding, "plan", ref, OnboardingPlan)
        status = self.record(binding, "plan-status", "plan-status:" + ref, PlanStatus)
        return dict(plan=plan, status=status, status_revision=status.revision,
                    eligibility="expired" if plan.expires_at <= datetime.now(UTC) else status.state)

    def approve(self, binding, ref, principal, key, envelope):
        """Record an approval decision on the plan digest."""
        decision = principal.require("onboarding:approve", binding.scope_ref)
        old, _, _ = self._existing(binding.scope_ref, "onboarding:approve", principal, key, envelope)
        if old:
            replay = self.replay_result(old, dict)
            replay["plan"] = OnboardingPlan.model_validate(replay["plan"])
            replay["status"] = PlanStatus.model_validate(replay["status"])
            return replay
        plan = self.record(binding, "plan", ref, OnboardingPlan)
        status = self.record(binding, "plan-status", "plan-status:" + ref, PlanStatus)
        self._expected(envelope, status)
        if status.state != "ready" or envelope.payload.plan_digest != plan.plan_digest:
            raise invalid("Plan is not eligible for this decision.", status=409)
        self.check_plan(plan, binding, principal)
        # Plans carry no requested_by_ref or submitted_by; the creator refs are the preparers.
        # Separation of duties (plan WP CON-1, T6 part 1): the preparer never approves, unless the profile turns it off.
        waiver = separation_of_duties_waiver(actor(principal) in {plan.created_by_ref, status.created_by_ref},
                                             invalid("The preparer cannot approve this plan.", "separation_of_duties", 403))
        if self.authority is None:
            raise invalid("A trusted current execution-authority issuer is required.",
                          "execution_authority_unavailable", 503)
        self.authority.approve(principal, plan, binding)
        by, approval_ref = actor(principal), new_ref("onboarding-approval")
        approval = OnboardingApproval(**header(approval_ref, binding.scope_ref, by),
                                      plan_ref=ref, plan_digest=plan.plan_digest,
                                      **envelope.payload.model_dump(exclude={"plan_digest"}),
                                      authorization_evidence_ref=decision, separation_of_duties=waiver)
        updated = changed(status, by, state="approved" if approval.decision == "approve" else "rejected",
                          approval_ref=approval_ref)
        projection = dict(plan=plan, status=updated, status_revision=updated.revision,
                          eligibility=updated.state)
        return self._commit(binding.scope_ref, "onboarding:approve", principal, key, envelope,
                     (Write(binding.scope_ref, "approval", approval_ref, approval),
                      Write(binding.scope_ref, "plan-status", status.ref, updated, status.revision)),
                     "plan-status", projection, result_ref=plan.ref)

    def apply(self, binding, ref, principal, key, envelope):
        """Start an operation for an approved plan digest."""
        principal.require("onboarding:apply", binding.scope_ref)
        old, command_ref, command_digest = self._existing(
            binding.scope_ref, "onboarding:apply", principal, key, envelope)
        if old:
            self.dispatch(binding.scope_ref, old.result_ref)
            return self.replay_result(old, OnboardingOperation)
        plan = self.record(binding, "plan", ref, OnboardingPlan)
        status = self.record(binding, "plan-status", "plan-status:" + ref, PlanStatus)
        self._expected(envelope, status)
        approval = self.record(binding, "approval", envelope.payload.approval_ref, OnboardingApproval)
        if (status.state != "approved" or status.approval_ref != approval.ref
                or envelope.payload.plan_digest != plan.plan_digest
                or approval.plan_digest != plan.plan_digest or approval.plan_ref != plan.ref
                or approval.decision != "approve"):
            raise invalid("Plan approval or exact digest is ineligible.", status=409)
        self.check_plan(plan, binding, principal)
        if self.authority is None:
            raise invalid("Current execution authority is unavailable.", status=503)
        by, operation_ref, now = actor(principal), new_ref("operation"), datetime.now(UTC)
        effect_refs = tuple("effect:" + operation_ref + ":" + value.effect_id for value in plan.effects)
        grant = self.authority.issue(principal, plan, binding, approval, effect_refs)
        grant = ExecutionGrantRef.model_validate(grant.model_dump(mode="json"))
        now = datetime.now(UTC)
        if (grant.scope_ref != binding.scope_ref or grant.approved_plan_ref != plan.ref
                or grant.approved_plan_digest != plan.plan_digest or grant.actor_ref != by
                or grant.allowed_effect_refs != effect_refs
                or not grant.not_before <= now < grant.expires_at <= plan.expires_at
                or grant.revocation_status != "current"):
            raise invalid("Execution grant differs from the exact approved plan.", status=409)
        operation = OnboardingOperation(
            **header(operation_ref, binding.scope_ref, by, now=now), plan_ref=ref,
            plan_digest=plan.plan_digest, command_digest=command_digest, command_key_ref=command_ref,
            requested_by_ref=by, execution_grant_ref=grant.ref, job_ref=new_ref("onboarding-job"),
            effect_refs=effect_refs,
        )
        job = OnboardingJob(**header(operation.job_ref, binding.scope_ref, by, now=now),
                            operation_ref=operation.ref)
        updated = changed(status, by, state="applying", operation_ref=operation_ref)
        event = OperationEvent(**header(operation_ref + ":event:00000001", binding.scope_ref, by),
                               operation_ref=operation_ref, sequence=1, event_type="operation.queued",
                               reason_code="durable_acceptance")
        outbox = DispatchOutbox(**header("outbox:" + operation_ref, binding.scope_ref, by),
                                operation_ref=operation_ref)
        self._commit(binding.scope_ref, "onboarding:apply", principal, key, envelope, (
            Write(binding.scope_ref, "operation", operation_ref, operation),
            Write(binding.scope_ref, "job", job.ref, job),
            Write(binding.scope_ref, "grant", grant.ref, grant),
            Write(binding.scope_ref, "plan-status", status.ref, updated, status.revision),
            Write(binding.scope_ref, event_kind(operation_ref), event.ref, event),
            Write(binding.scope_ref, "outbox", outbox.ref, outbox),
        ), "operation", operation)
        self.dispatch(binding.scope_ref, operation_ref)
        return operation

    def dispatch(self, scope, operation_ref):
        """Deliver an operation's outbox row to the dispatcher once."""
        outbox = self.repository.get(scope, "outbox", "outbox:" + operation_ref, DispatchOutbox)
        if outbox is None or outbox.delivered or self.dispatcher is None:
            return
        try:
            self.dispatcher(scope, operation_ref)
        except Exception:
            # Durable queued/outbox state is authoritative; acceptance is not lost.
            updated = changed(outbox, "service:aigp-onboarding", attempts=outbox.attempts + 1)
        else:
            updated = changed(outbox, "service:aigp-onboarding", delivered=True,
                              attempts=outbox.attempts + 1)
        self.repository.replace(scope, "outbox", outbox.ref, updated, outbox.revision)

    def reconcile(self, binding, ref, principal, key, envelope):
        """Request a reconciliation of the binding."""
        principal.require("onboarding:reconcile", binding.scope_ref)
        old, command_ref, command_digest = self._existing(
            binding.scope_ref, "onboarding:reconcile", principal, key, envelope)
        request_ref = "reconcile-outbox:" + command_ref.removeprefix("command:")
        if old:
            self.dispatch_reconciliation(binding.scope_ref, request_ref)
            return self.replay_result(old, OnboardingOperation)
        operation = self.record(binding, "operation", ref, OnboardingOperation)
        self._expected(envelope, operation)
        if operation.state not in {"waiting_provider", "reconciliation_required", "running"}:
            raise invalid("Operation has no eligible reconciliation work.", status=409)
        # Record a read-only continuation request; a new grant is needed for another mutation.
        request = ReconciliationOutbox(
            **header(request_ref, binding.scope_ref, actor(principal)), operation_ref=ref,
            expected_operation_revision=operation.revision, mode=envelope.payload.mode,
            request_digest=command_digest, requested_by_ref=actor(principal),
        )
        self._commit(binding.scope_ref, "onboarding:reconcile", principal, key, envelope,
                     (Write(binding.scope_ref, "reconcile-outbox", request.ref, request),),
                     "operation", operation)
        self.dispatch_reconciliation(binding.scope_ref, request_ref)
        return operation

    def dispatch_reconciliation(self, scope, request_ref):
        """Deliver a reconciliation outbox row to the dispatcher once."""
        request = self.repository.get(scope, "reconcile-outbox", request_ref, ReconciliationOutbox)
        if request is None or request.delivered or self.dispatcher is None:
            return
        try:
            self.dispatcher(scope, request.operation_ref, mode=request.mode,
                            expected_revision=request.expected_operation_revision,
                            reconciliation_ref=request.ref)
        except Exception:
            updated = changed(request, "service:aigp-onboarding", attempts=request.attempts + 1)
        else:
            updated = changed(request, "service:aigp-onboarding", delivered=True,
                              attempts=request.attempts + 1)
        self.repository.replace(scope, "reconcile-outbox", request.ref, updated, request.revision)

    def dispatch_pending(self, scope):
        """Trusted scoped outbox sweeper; delivery remains at least once."""
        for kind, model in (("outbox", DispatchOutbox), ("reconcile-outbox", ReconciliationOutbox)):
            after = None
            while True:
                records, after = self.repository.page(scope, kind, model, limit=100, after=after)
                for record in records:
                    if not record.delivered:
                        if kind == "outbox":
                            self.dispatch(scope, record.operation_ref)
                        else:
                            self.dispatch_reconciliation(scope, record.ref)
                if after is None:
                    break

    def operation_projection(self, binding, ref):
        """Return the operation and its effect records."""
        from aigp_console_api.onboarding_contracts import EffectRecord
        operation = self.record(binding, "operation", ref, OnboardingOperation)
        effects = [self.repository.get(binding.scope_ref, "effect", effect_ref, EffectRecord)
                   for effect_ref in operation.effect_refs]
        return dict(operation=operation, status_revision=operation.revision,
                    effects=[record for record in effects if record is not None],
                    undispatched_effect_refs=[ref for ref, value in zip(operation.effect_refs, effects, strict=True)
                                             if value is None])

    def services(self, principal, scope, *, limit=25, cursor=None):
        """Return one page of service projections in a scope."""
        return self.page(principal, scope, "service", ServiceProjection, limit=limit, cursor=cursor)

    def artifact(self, binding, ref, principal):
        """Return an artifact inventory entry after checking read access."""
        principal.require("onboarding:read", binding.scope_ref)
        inventory = self.record(binding, "artifact", ref, ArtifactInventory)
        for action in inventory.required_read_actions:
            principal.require(action, binding.scope_ref)
        return inventory.artifact, self.repository.get_artifact(binding.scope_ref, inventory.artifact)


def service_from_environment(console_state=None):
    """Build the OnboardingService from the Console environment."""
    raw = os.getenv("AIGP_CONSOLE_ONBOARDING_POLICIES_JSON", "[]")
    values = json.loads(raw)
    if not isinstance(values, list):
        raise RuntimeError("Onboarding policies must be a trusted JSON list")
    policies = tuple(AllocationPolicy.model_validate(value) for value in values)
    cursor_secret = os.getenv("AIGP_CONSOLE_ONBOARDING_CURSOR_KEY")
    secret_ref = os.getenv("AIGP_CONSOLE_ONBOARDING_CURSOR_SECRET")
    if secret_ref:
        import boto3

        from agentic_harness.shared.aws import sdk_config
        response = boto3.client("secretsmanager", region_name=os.getenv("AWS_REGION"),
                                config=sdk_config(connect_timeout=3, read_timeout=5)).get_secret_value(
                                    SecretId=secret_ref)
        secret = json.loads(response["SecretString"])
        cursor_secret = secret["cursor_key"]
    dispatcher = None
    from aigp_console_api.integrations import dispatcher_from_environment
    bridge = dispatcher_from_environment()
    if bridge is not None:
        def dispatcher(scope, operation_ref, **continuation):
            return bridge.dispatch(operation="aigp.console.onboarding.requested",
                                   detail=dict(scope_ref=scope, operation_ref=operation_ref,
                                               **continuation))
    service = OnboardingService(repository_from_environment(), console_state=console_state,
                                policies=policies,
                                dispatcher=dispatcher,
                                cursor_key=None if cursor_secret is None else cursor_secret.encode())
    factory = os.getenv("AIGP_CONSOLE_ONBOARDING_FACTORY")
    if factory:
        # Trusted deployment configuration only; never a client field.
        import importlib
        module, separator, attribute = factory.partition(":")
        if not separator:
            raise RuntimeError("Onboarding factory requires a configured module:function")
        getattr(importlib.import_module(module), attribute)(service)
    return service
