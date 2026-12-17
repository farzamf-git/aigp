"""Approved platform catalogue registration, never inferred runtime admission.

This composition owns application entries in AIGP's scoped catalogue. Other
providers own workload deployment, identity administration, gateway routes,
budget enforcement and ordinary-traffic verification. Their absence cannot
be converted into a successful activation by registering metadata.
"""

from __future__ import annotations

import hashlib
from collections.abc import Callable
from datetime import UTC, datetime, timedelta
from types import SimpleNamespace
from typing import Annotated, Literal
from uuid import uuid4

from fastapi import Depends, Header, Query
from pydantic import Field, model_validator

from agentic_harness.shared.contracts import ImmutableSchema
from agentic_harness.shared.identity import PrincipalIdentity
from aigp_console_api.auth import ConsolePrincipal, resolve_principal
from aigp_console_api.onboarding.executor import (
    TARGET_SCOPE,
    Completed,
    RegisteredEffect,
    Uncertain,
)
from aigp_console_api.onboarding.observation_contracts import RuntimeInfrastructureEvidence
from aigp_console_api.onboarding.service import actor, header, invalid
from aigp_console_api.onboarding_contracts import (
    AllocationPolicy,
    ApplicationWorkspaceMetadata,
    ArtifactInventory,
    ArtifactRef,
    BootstrapInputBundleRef,
    CompensationPolicy,
    EffectPayloadRef,
    EffectPrecondition,
    EffectRecord,
    EnvironmentBinding,
    ExecutionGrantRef,
    ModelHeader,
    MutationEnvelope,
    OnboardingOperation,
    OnboardingPage,
    OnboardingPlan,
    PlannedEffect,
    PlanPreview,
    PlanStatus,
    ReadSetSubject,
    ServiceProjection,
    SourceBinding,
    TargetFence,
    VerificationRecord,
    VerificationRequirement,
    canonical_bytes,
    changed,
    content_digest,
)
from aigp_console_api.onboarding_repository import Check, Write

ENTRY_KIND = "platform-service-entry"
ACTION = "registry:register"
ADAPTER = "adapter:aigp-platform-catalogue@v1"
CHECK = "platform-catalogue-readback"
REFRESH_KIND = "platform-catalogue-refresh"
REFRESH_ADAPTER = "adapter:aigp-platform-catalogue-refresh@v1"
REFRESH_CHECK = "platform-catalogue-refresh-readback"
REFRESH_HISTORY = "platform-service-entry-history"
REFRESH_READ_SET = "platform-catalogue-prior-state"
Principal = Annotated[ConsolePrincipal, Depends(resolve_principal)]
Key = Annotated[str, Header(alias="Idempotency-Key", min_length=1, max_length=128)]


class ApprovedService(ImmutableSchema):
    service_ref: str = Field(min_length=1, max_length=512)
    owner: Literal["contracts", "config", "aws", "identity", "observability", "context", "prompts",
                   "policies", "guardrails", "hitl", "evaluation", "health", "finops",
                   "agentcore_runtime", "inference", "orchestration", "durable", "memory",
                   "cache", "rag", "gateway", "registry", "routing", "deployment", "iam", "ci", "cd"]
    display_name: str = Field(min_length=1, max_length=256)
    provider_binding_ref: str | None = Field(default=None, min_length=1, max_length=512)
    configuration_digest: str = Field(pattern=r"^sha256:[0-9a-f]{64}$")
    policy_ref: str = Field(min_length=1, max_length=512)
    provider: str | None = Field(default=None, min_length=1, max_length=128)
    location_ref: str | None = Field(default=None, min_length=1, max_length=512)


class ApprovedRegistrationProfile(ImmutableSchema):
    allocation_policy: AllocationPolicy
    source_revision: str = Field(min_length=1, max_length=256)
    sdk_release_ref: str = Field(min_length=1, max_length=512)
    services: tuple[ApprovedService, ...] = Field(min_length=1, max_length=32)

    @model_validator(mode="after")
    def exact_profile(self):
        if not self.allocation_policy.application_ref or not self.allocation_policy.scope_ref:
            raise ValueError("Platform registration profiles require exact application/environment scopes")
        if (len(self.allocation_policy.permitted_repository_refs) != 1
                or not self.allocation_policy.permitted_owner_refs
                or not self.allocation_policy.permitted_data_classification_refs):
            raise ValueError("Registration profiles require one exact source and nonempty owner/classification policy")
        if len({service.service_ref for service in self.services}) != len(self.services):
            raise ValueError("Approved service references must be unique")
        return self


class PlatformConfiguration(ImmutableSchema):
    schema_version: Literal["aigp.platform-registration.v1"] = "aigp.platform-registration.v1"
    profiles: tuple[ApprovedRegistrationProfile, ...] = Field(min_length=1, max_length=128)
    # Private deployment-owned actor lookup; never included in public projections.
    actor_usernames: dict[str, str] = Field(default_factory=dict, max_length=1024)

    @model_validator(mode="after")
    def unique_scopes(self):
        scopes = [profile.allocation_policy.scope_ref for profile in self.profiles]
        identities = [(profile.allocation_policy.application_ref, profile.allocation_policy.environment)
                      for profile in self.profiles]
        policies = [profile.allocation_policy.policy_ref for profile in self.profiles]
        if (len(scopes) != len(set(scopes)) or len(identities) != len(set(identities))
                or len(policies) != len(set(policies))):
            raise ValueError("Platform registration profiles require unique scopes and composite identities")
        if any(not key or not value or len(key) > 512 or len(value) > 256
               or key != key.strip() or value != value.strip()
               or any(ord(char) < 32 or ord(char) == 127 for char in key + value)
               for key, value in self.actor_usernames.items()):
            raise ValueError("Platform actor lookup is invalid")
        return self


def registration_configuration_digest(configuration):
    """Preserve approved registration authority when presentation evidence changes.

    Retain every pre-existing configuration field, including actor lookup and
    approved native runtime bindings. Only newly introduced inventory/ownership
    projections are excluded; the separately pinned artifact still protects
    their full content integrity.
    """
    values = configuration.model_dump(
        mode="json", exclude={"resource_inventory", "application_ownership"})
    # Empty optional native seams were absent from already-approved receipts.
    # Any selected adapter/feed authority must still bind those receipt bytes.
    for key in ("application_adapters", "consumer_projection_bindings"):
        if values.get(key) == []:
            values.pop(key)
    if values.get("shared_gateway") is None:
        values.pop("shared_gateway", None)
    # Legacy catalogue/runtime-only registrations have no retention consumer.
    # Keep any selected native feed, Gateway or opaque application adapter bound
    # to the reviewed value; the full pinned artifact always retains the field.
    if not values.get("consumer_projection_bindings") and not values.get("shared_gateway") \
            and not values.get("application_adapters"):
        values.pop("consumer_observation_retention_seconds", None)
    return content_digest(values)


class RegistrationInputPayload(ImmutableSchema):
    service_refs: tuple[str, ...] = Field(min_length=1, max_length=32)

    @model_validator(mode="after")
    def unique_services(self):
        if len(set(self.service_refs)) != len(self.service_refs):
            raise ValueError("Registration service references must be unique")
        return self


class RegistrationInput(ModelHeader):
    subject: BootstrapInputBundleRef
    service_refs: tuple[str, ...]
    configuration_digest: str
    coverage: Literal["platform-catalogue-registration-only"] = "platform-catalogue-registration-only"


class RegistrationPayload(ImmutableSchema):
    application_ref: str
    environment: str
    scope_ref: str
    service: ApprovedService
    configuration_digest: str


class RegisteredService(ModelHeader):
    application_ref: str
    environment: str
    service: ApprovedService
    content_digest: str
    operation_ref: str
    # This is deliberately a catalogue condition, not a provider observation.
    status: Literal["registered"] = "registered"
    coverage: Literal["platform-catalogue-registration-only"] = "platform-catalogue-registration-only"


class RegistrationRefreshPayload(RegistrationPayload):
    """New wire contract; legacy RegistrationPayload remains byte-compatible."""

    prior_entry: RegisteredService
    prior_projection: ServiceProjection

    def desired_entry(self):
        return RegistrationPayload.model_validate(self.model_dump(
            mode="json", exclude={"prior_entry", "prior_projection"}))


class CatalogueRefreshHistory(ModelHeader):
    prior_entry: RegisteredService
    prior_projection: ServiceProjection
    updated_entry: RegisteredService
    updated_projection: ServiceProjection
    operation_ref: str
    effect_ref: str
    payload_artifact: ArtifactRef
    coverage: Literal["platform-catalogue-registration-only"] = "platform-catalogue-registration-only"


def refresh_history_ref(payload):
    return "platform-catalogue-refresh:" + content_digest(payload).removeprefix("sha256:")


def catalogue_state(entry, projection):
    if entry is None or projection is None:
        return None
    return SimpleNamespace(revision=entry.revision,
                           digest=content_digest({"entry": entry, "projection": projection}),
                           provider_version=str(projection.revision))


def validate_refresh_identity(payload, binding):
    before, projection = payload.prior_entry, payload.prior_projection
    identity = ("service_ref", "owner", "provider_binding_ref", "provider", "location_ref")
    if (before.ref != entry_ref(payload.service.service_ref)
            or projection.ref != before.ref
            or before.scope_ref != binding.scope_ref or projection.scope_ref != binding.scope_ref
            or before.application_ref != binding.application_ref
            or before.environment != binding.environment
            or payload.application_ref != binding.application_ref
            or payload.environment != binding.environment or payload.scope_ref != binding.scope_ref
            or projection.owner != before.service.owner
            or any(getattr(before.service, field) != getattr(payload.service, field) for field in identity)):
        raise invalid("Catalogue refresh cannot change application, service, provider or owner identity.",
                      "catalogue_refresh_identity_changed", 409)


class ActorAuthority(ModelHeader):
    identity: PrincipalIdentity
    approved_configuration_digest: str
    authorization_decision_ref: str


def entry_ref(service_ref):
    return "platform-service:" + content_digest(service_ref).removeprefix("sha256:")


def catalogue_target(scope_ref, service_ref):
    return f"aigp-platform-catalogue/{scope_ref}/{service_ref}"


def profile_for(configuration, binding):
    profile = next((value for value in configuration.profiles
                    if value.allocation_policy.scope_ref == binding.scope_ref
                    and value.allocation_policy.application_ref == binding.application_ref
                    and value.allocation_policy.environment == binding.environment), None)
    if profile is None:
        raise invalid("No approved registration profile exists for this exact application/environment.",
                      "registration_profile_unavailable", 503)
    policy = profile.allocation_policy
    if (policy.security_domain_ref != binding.security_domain_ref
            or policy.policy_ref != binding.environment_policy_ref
            or policy.source_policy_ref != binding.source_policy_ref
            or policy.platform_baseline_ref != binding.platform_baseline_ref
            or policy.platform_baseline_version != binding.platform_baseline_version
            or policy.platform_baseline_digest != binding.platform_baseline_digest):
        raise invalid("The allocated baseline differs from the approved platform registration profile.",
                      "registration_profile_changed", 409)
    return profile


def artifact(content, *, schema_ref, publisher="service:aigp-platform-registration"):
    data = canonical_bytes(content)
    descriptor = ArtifactRef(
        artifact_ref="artifact:" + content_digest(content).removeprefix("sha256:"),
        digest=content_digest(content), media_type="application/json", size_bytes=len(data),
        schema_ref=schema_ref, publisher_ref=publisher,
    )
    return descriptor, data


class PlatformCatalogueAdapter:
    def __init__(self, service, configuration):
        self.service, self.repository, self.configuration = service, service.repository, configuration

    def _payload(self, context):
        payload = context.provider_payload
        return self._validate_payload(context, payload)

    def _validate_payload(self, context, payload):
        profile = profile_for(self.configuration, context.binding)
        expected = next((item for item in profile.services if item.service_ref == payload.service.service_ref), None)
        if (expected != payload.service or payload.application_ref != context.binding.application_ref
                or payload.environment != context.binding.environment
                or payload.scope_ref != context.binding.scope_ref
                or payload.configuration_digest != registration_configuration_digest(self.configuration)
                or content_digest(payload) != context.effect.desired_postcondition_digest
                or entry_ref(payload.service.service_ref) != context.effect.target_binding_ref):
            raise invalid("Catalogue entry differs from its exact approved platform configuration.",
                          "registration_configuration_changed", 409)
        return payload

    def start(self, context):
        payload = self._payload(context)
        ref = context.effect.target_binding_ref
        current = self.repository.get(payload.scope_ref, ENTRY_KIND, ref, RegisteredService)
        if current is not None:
            if current.content_digest != content_digest(payload):
                raise invalid("A different owned catalogue entry requires a new reviewed update.", status=409)
            return Completed("identical_catalogue_entry_already_registered")
        row = RegisteredService(
            **header(ref, payload.scope_ref, context.grant.actor_ref),
            application_ref=payload.application_ref, environment=payload.environment,
            service=payload.service, content_digest=content_digest(payload),
            operation_ref=context.operation.ref,
        )
        projection = ServiceProjection(
            **header(ref, payload.scope_ref, context.grant.actor_ref),
            owner=payload.service.owner, display_name=payload.service.display_name,
            state="configured" if payload.service.provider_binding_ref else "unavailable",
            policy_ref=payload.service.policy_ref,
        )
        self.repository.transaction((
            Write(payload.scope_ref, ENTRY_KIND, ref, row),
            Write(payload.scope_ref, "service", ref, projection),
        ))
        return Completed("platform_catalogue_entry_registered")

    def poll(self, context, external):
        return Uncertain("catalogue_has_no_external_operation")

    def reconcile(self, context):
        payload = self._payload(context)
        row = self.repository.get(payload.scope_ref, ENTRY_KIND,
                                  context.effect.target_binding_ref, RegisteredService)
        return (Completed("catalogue_entry_reconciled")
                if row is not None and row.content_digest == content_digest(payload)
                else Uncertain("catalogue_entry_requires_review"))

    def read_back(self, context):
        payload = self._payload(context)
        # A separate consistent datastore read, not the start return value.
        row = self.repository.get(payload.scope_ref, ENTRY_KIND,
                                  context.effect.target_binding_ref, RegisteredService)
        expected = {
            "application_ref": payload.application_ref, "environment": payload.environment,
            "scope_ref": payload.scope_ref, "service": payload.service.model_dump(mode="json"),
            "content_digest": content_digest(payload),
        }
        if row is None or any(getattr(row, key) != getattr(payload, key) for key in
                              ("application_ref", "environment", "scope_ref", "service")) \
                or row.content_digest != context.effect.desired_postcondition_digest:
            raise invalid("Independent catalogue entry read-back does not match.", status=409)
        proof, data = artifact(expected, schema_ref="schema:platform-catalogue-readback@v1")
        self.repository.put_artifact(payload.scope_ref, proof, data)
        now = datetime.now(UTC)
        return (VerificationRecord(
            **header("verification:" + str(uuid4()), payload.scope_ref, "service:aigp-catalogue-verifier"),
            subject_ref=row.ref, subject_digest=row.content_digest, check_id=CHECK,
            check_version="1", source="aigp-catalogue-consistent-read", outcome="passed",
            observed_at=now, expires_at=now + timedelta(minutes=5), evidence_artifact=proof,
            coverage="Exact owned AIGP catalogue entry only; no provider configuration, "
                     "runtime health, gateway enforcement, costs or ordinary-traffic claim.",
        ),)


class PlatformCatalogueRefreshAdapter(PlatformCatalogueAdapter):
    def _refresh(self, context):
        payload = RegistrationRefreshPayload.model_validate(context.provider_payload)
        validate_refresh_identity(payload, context.binding)
        self._validate_payload(context, payload.desired_entry())
        return payload

    def _payload(self, context):
        return self._refresh(context).desired_entry()

    def _history(self, context, payload):
        history = self.repository.get(payload.scope_ref, REFRESH_HISTORY,
                                      refresh_history_ref(payload), CatalogueRefreshHistory)
        planned = next((value for value in context.plan.effects
                        if value.effect_id == context.effect.effect_id), None)
        if (history is None or planned is None
                or context.effect.dispatch_at is None
                or history.ref != refresh_history_ref(payload) or history.scope_ref != payload.scope_ref
                or history.revision != 1
                or history.operation_ref != context.operation.ref
                or history.effect_ref != context.effect.ref
                or history.payload_artifact != planned.payload.input_artifact
                or history.prior_entry != payload.prior_entry
                or history.prior_projection != payload.prior_projection
                or history.updated_entry.operation_ref != context.operation.ref
                or history.updated_entry.content_digest != content_digest(payload.desired_entry())
                or history.updated_entry.revision != payload.prior_entry.revision + 1
                or history.updated_projection.revision != payload.prior_projection.revision + 1
                or history.updated_entry.service != payload.service
                or history.updated_entry.application_ref != payload.application_ref
                or history.updated_entry.environment != payload.environment
                or history.updated_entry.scope_ref != payload.scope_ref
                or history.updated_entry.ref != context.effect.target_binding_ref
                or history.updated_projection.ref != history.updated_entry.ref
                or history.updated_projection.scope_ref != payload.scope_ref
                or history.updated_projection.owner != payload.service.owner
                or history.updated_projection.display_name != payload.service.display_name
                or history.updated_projection.policy_ref != payload.service.policy_ref
                or history.updated_projection.observation_ref is not None
                or history.updated_projection.state != (
                    "configured" if payload.service.provider_binding_ref else "unavailable")
                or any(getattr(history, field) != context.operation.requested_by_ref
                       or getattr(history.updated_entry, field) != context.operation.requested_by_ref
                       or getattr(history.updated_projection, field) != context.operation.requested_by_ref
                       for field in ("updated_by_ref",))
                or history.created_by_ref != context.operation.requested_by_ref
                or history.created_at < context.effect.dispatch_at
                or history.updated_at != history.created_at
                or any(getattr(history.updated_entry, field) != getattr(payload.prior_entry, field)
                       or getattr(history.updated_projection, field) != getattr(payload.prior_projection, field)
                       for field in ("created_at", "created_by_ref"))):
            return None
        entry = self.repository.get(payload.scope_ref, ENTRY_KIND,
                                    context.effect.target_binding_ref, RegisteredService)
        projection = self.repository.get(payload.scope_ref, "service",
                                         context.effect.target_binding_ref, ServiceProjection)
        return history if entry == history.updated_entry and projection == history.updated_projection else None

    def _dispatch_checks(self, context):
        assert_authority = getattr(context, "assert_current_dispatch_authority", None)
        if not callable(assert_authority):
            raise invalid("Catalogue refresh requires current trusted dispatch authority.", status=503)
        assert_authority()
        scope = context.binding.scope_ref
        records = (
            ("operation", context.operation, OnboardingOperation),
            ("grant", context.grant, ExecutionGrantRef),
            ("binding", context.binding, EnvironmentBinding),
            ("effect", context.effect, EffectRecord),
        )
        checks = []
        for kind, expected, model in records:
            current = self.repository.get(scope, kind, expected.ref, model)
            if current != expected:
                raise invalid("Catalogue refresh authority changed after dispatch checks.", status=409)
            checks.append(Check(scope, kind, expected.ref, expected.revision))
        now = datetime.now(UTC)
        if (context.operation.state != "running" or context.effect.state != "dispatching"
                or context.grant.revocation_status != "current"
                or not context.grant.not_before <= now < context.grant.expires_at):
            raise invalid("Catalogue refresh dispatch is no longer eligible.", status=403)
        key = "target-fence:" + hashlib.sha256(catalogue_target(
            scope, context.provider_payload.service.service_ref).encode()).hexdigest()
        fence = self.repository.get(TARGET_SCOPE, "target", key, TargetFence)
        if (fence is None or fence.ref != key or fence.scope_ref != TARGET_SCOPE
                or fence.target_binding_ref != context.effect.target_binding_ref
                or fence.operation_ref != context.operation.ref or fence.effect_ref != context.effect.ref
                or fence.epoch != context.effect.target_epoch or not fence.unresolved):
            raise invalid("Catalogue target ownership changed before refresh.", status=409)
        status = self.repository.get(scope, "plan-status", "plan-status:" + context.plan.ref, PlanStatus)
        if (status is None or status.scope_ref != scope or status.plan_ref != context.plan.ref
                or status.plan_digest != context.plan.plan_digest
                or status.operation_ref != context.operation.ref or status.state != "applying"):
            raise invalid("Catalogue refresh no longer owns its approved plan status.", status=409)
        return (*checks, Check(TARGET_SCOPE, "target", key, fence.revision),
                Check(scope, "plan-status", status.ref, status.revision))

    def start(self, context):
        payload = self._refresh(context)
        if self._history(context, payload) is not None:
            return Completed("identical_reviewed_catalogue_refresh_already_recorded")
        ref, scope = context.effect.target_binding_ref, payload.scope_ref
        before = self.repository.get(scope, ENTRY_KIND, ref, RegisteredService)
        projection = self.repository.get(scope, "service", ref, ServiceProjection)
        if before != payload.prior_entry or projection != payload.prior_projection:
            raise invalid("Reviewed catalogue state changed before refresh.",
                          "catalogue_refresh_conflict", 409)
        updated = changed(before, context.grant.actor_ref, service=payload.service,
                          content_digest=content_digest(payload.desired_entry()),
                          operation_ref=context.operation.ref)
        # Metadata refresh never carries forward a runtime verification label.
        projected = changed(projection, context.grant.actor_ref, owner=payload.service.owner,
                            display_name=payload.service.display_name,
                            policy_ref=payload.service.policy_ref, observation_ref=None,
                            state="configured" if payload.service.provider_binding_ref else "unavailable")
        planned = next(value for value in context.plan.effects
                       if value.effect_id == context.effect.effect_id)
        history = CatalogueRefreshHistory(
            **header(refresh_history_ref(payload), scope, context.grant.actor_ref),
            prior_entry=before, prior_projection=projection,
            updated_entry=updated, updated_projection=projected,
            operation_ref=context.operation.ref, effect_ref=context.effect.ref,
            payload_artifact=planned.payload.input_artifact,
        )
        checks = self._dispatch_checks(context)
        self.repository.transaction((
            *checks,
            Write(scope, ENTRY_KIND, ref, updated, before.revision),
            Write(scope, "service", ref, projected, projection.revision),
            Write(scope, REFRESH_HISTORY, history.ref, history),
        ))
        return Completed("reviewed_catalogue_entry_refreshed")

    def reconcile(self, context):
        payload = self._refresh(context)
        return (Completed("reviewed_catalogue_refresh_reconciled")
                if self._history(context, payload) is not None
                else Uncertain("catalogue_refresh_requires_review"))

    def read_back(self, context):
        payload = self._refresh(context)
        history = self._history(context, payload)
        if history is None:
            raise invalid("Independent catalogue refresh history or current state differs.", status=409)
        proof, data = artifact(history, schema_ref="schema:platform-catalogue-refresh-readback@v1")
        self.repository.put_artifact(payload.scope_ref, proof, data)
        now = datetime.now(UTC)
        return (VerificationRecord(
            **header("verification:" + str(uuid4()), payload.scope_ref, "service:aigp-catalogue-verifier"),
            subject_ref=history.updated_entry.ref,
            subject_digest=history.updated_entry.content_digest,
            check_id=REFRESH_CHECK, check_version="1",
            source="aigp-catalogue-consistent-read", outcome="passed",
            observed_at=now, expires_at=now + timedelta(minutes=5), evidence_artifact=proof,
            coverage="Exact reviewed catalogue metadata transition and retained prior entry only; "
                     "no provider configuration, runtime health, enforcement, costs or ordinary-traffic claim.",
        ),)


class PlatformExecutionAuthority:
    def __init__(self, service, configuration, principal_resolver: Callable):
        self.service, self.configuration, self.principal_resolver = service, configuration, principal_resolver

    def approve(self, principal, plan, binding):
        profile_for(self.configuration, binding)
        if principal.identity.security_domain_id != binding.security_domain_ref:
            raise invalid("Approval identity belongs to another security domain.", status=403)
        principal.require("onboarding:approve", binding.scope_ref)
        principal.require(ACTION, binding.scope_ref)

    @staticmethod
    def _current_identity(original, current, binding):
        fields = ("subject_key", "identity_provider", "principal_type", "issuer_id",
                  "provider_tenant_id", "security_domain_id", "client_id")
        if (any(getattr(original, field) != getattr(current, field) for field in fields)
                or current.security_domain_id != binding.security_domain_ref):
            raise invalid("Current identity differs from the approved scoped caller.", status=403)

    def issue(self, principal, plan, binding, approval, effect_refs):
        principal.require("onboarding:apply", binding.scope_ref)
        principal.require(ACTION, binding.scope_ref)
        # Current provider lookup is required already at issuance, not only in worker.
        current = self.principal_resolver(principal.identity)
        self._current_identity(principal.identity, current.identity, binding)
        current.require("onboarding:apply", binding.scope_ref)
        decision = current.require(ACTION, binding.scope_ref)
        now = datetime.now(UTC)
        ref = "grant:" + str(uuid4())
        identity_ref = "actor-authority:" + ref
        expiry = min(now + timedelta(minutes=5), plan.expires_at)
        if principal.identity.expires_at is not None:
            expiry = min(expiry, principal.identity.expires_at)
        if expiry <= now:
            raise invalid("Authenticated identity expired before grant issuance.", status=403)
        identity = ActorAuthority(
            **header(identity_ref, binding.scope_ref, actor(principal)), identity=principal.identity,
            approved_configuration_digest=registration_configuration_digest(self.configuration),
            authorization_decision_ref=decision,
        )
        self.service.repository.insert(binding.scope_ref, "actor-authority", identity_ref, identity)
        return ExecutionGrantRef(
            **header(ref, binding.scope_ref, actor(principal)), grant_ref=ref,
            issuer_ref="issuer:aigp-platform-registration", approved_plan_ref=plan.ref,
            approved_plan_digest=plan.plan_digest, actor_ref=actor(principal),
            allowed_effect_refs=effect_refs, not_before=now, expires_at=expiry,
            authorization_evidence_ref=identity_ref,
        )

    def authorize(self, grant, plan, effect, binding, *, mutation):
        profile_for(self.configuration, binding)
        if plan.purpose != "bootstrap" or effect.action != ACTION:
            raise invalid("Platform catalogue authority cannot execute another purpose.", status=403)
        if not mutation:
            # Recovery is the currently configured service's exact scoped read
            # authority; revocation/expiry of the human write does not revive it.
            return
        authority = self.service.repository.get(
            binding.scope_ref, "actor-authority", grant.authorization_evidence_ref, ActorAuthority)
        if (authority is None or authority.approved_configuration_digest != registration_configuration_digest(self.configuration)
                or f"principal:{authority.identity.identity_provider}:{authority.identity.subject_key}" != grant.actor_ref):
            raise invalid("Current execution identity record differs from this grant.", status=403)
        principal = self.principal_resolver(authority.identity)
        self._current_identity(authority.identity, principal.identity, binding)
        principal.require("onboarding:apply", binding.scope_ref)
        principal.require(ACTION, binding.scope_ref)


class PlatformRegistrationComposition:
    def __init__(self, service, configuration, *, principal_resolver):
        self.service, self.repository, self.configuration = service, service.repository, configuration
        self.adapter = PlatformCatalogueAdapter(service, configuration)
        service.authority = PlatformExecutionAuthority(service, configuration, principal_resolver)
        service.planners["bootstrap"] = self.plan
        service.adapters["platform-catalogue-registration"] = RegisteredEffect(
            owner="registry", adapter_ref=ADAPTER, adapter_version="1",
            actions=frozenset({ACTION}), payload_model=RegistrationPayload, adapter=self.adapter,
            ownership_validator=self.validate_ownership,
            target_identity_resolver=lambda effect, binding: catalogue_target(
                binding.scope_ref, self._service_for_effect(effect, binding).service_ref),
            purposes=frozenset({"bootstrap"}),
        )
        self.refresh_adapter = PlatformCatalogueRefreshAdapter(service, configuration)
        service.adapters[REFRESH_KIND] = RegisteredEffect(
            owner="registry", adapter_ref=REFRESH_ADAPTER, adapter_version="1",
            actions=frozenset({ACTION}), payload_model=RegistrationRefreshPayload,
            adapter=self.refresh_adapter, ownership_validator=self.validate_ownership,
            target_identity_resolver=lambda effect, binding: catalogue_target(
                binding.scope_ref, self._service_for_effect(effect, binding).service_ref),
            purposes=frozenset({"bootstrap"}),
        )
        previous_read_set = service.read_set_resolver
        previous_transition = service.read_set_transition_resolver
        service.read_set_resolver = lambda binding, subject: self.read_set(
            binding, subject, previous_read_set)
        service.read_set_transition_resolver = lambda binding, subject, operation_ref, plan_ref: self.transition_read_set(
            binding, subject, operation_ref, plan_ref, previous_transition)
        service.platform_registration = self

    def _refresh_subject(self, binding, subject):
        if subject.subject_kind != REFRESH_READ_SET:
            return None
        inventory = self.service.record(binding, "artifact", subject.subject_ref, ArtifactInventory)
        if inventory.artifact.schema_ref != "schema:platform-catalogue-refresh@v1":
            raise invalid("Catalogue read set has a different owner schema.", status=409)
        from aigp_console_api.onboarding.canonical import parse_finite_json

        payload = RegistrationRefreshPayload.model_validate(parse_finite_json(
            self.repository.get_artifact(binding.scope_ref, inventory.artifact)))
        validate_refresh_identity(payload, binding)
        prior = catalogue_state(payload.prior_entry, payload.prior_projection)
        if (subject.logical_revision != prior.revision or subject.digest != prior.digest
                or subject.provider_version != prior.provider_version):
            raise invalid("Catalogue planning subject does not pin its exact prior state.", status=409)
        return payload

    def read_set(self, binding, subject, previous=None):
        payload = self._refresh_subject(binding, subject)
        if payload is None:
            return previous(binding, subject) if previous is not None else None
        ref = entry_ref(payload.service.service_ref)
        return catalogue_state(
            self.repository.get(binding.scope_ref, ENTRY_KIND, ref, RegisteredService),
            self.repository.get(binding.scope_ref, "service", ref, ServiceProjection),
        )

    def transition_read_set(self, binding, subject, operation_ref, current_plan_ref, previous=None):
        payload = self._refresh_subject(binding, subject)
        if payload is None:
            return previous(binding, subject, operation_ref, current_plan_ref) if previous is not None else None
        operation = self.repository.get(binding.scope_ref, "operation", operation_ref, OnboardingOperation)
        if (operation is None or operation.scope_ref != binding.scope_ref
                or operation.ref != operation_ref or operation.plan_ref != current_plan_ref):
            return None
        plan = self.repository.get(binding.scope_ref, "plan", operation.plan_ref, OnboardingPlan)
        if (plan is None or plan.ref != current_plan_ref
                or plan.purpose != "bootstrap" or plan.scope_ref != binding.scope_ref
                or operation.plan_digest != plan.plan_digest
                or plan.plan_digest != content_digest(plan.content()) or subject not in plan.read_set):
            return None
        matches = [value for value in plan.effects
                   if value.payload.kind == REFRESH_KIND
                   and value.payload.input_artifact.artifact_ref == subject.subject_ref
                   and subject.subject_ref in value.precondition.read_set_subject_refs]
        if len(matches) != 1:
            return None
        planned = matches[0]
        effect = self.repository.get(binding.scope_ref, "effect",
            "effect:" + operation.ref + ":" + planned.effect_id, EffectRecord)
        if (effect is None or effect.state not in {"dispatching", "applied", "verified"}
                or effect.operation_ref != operation.ref
                or effect.scope_ref != binding.scope_ref or effect.dispatch_at is None
                or effect.ref != "effect:" + operation.ref + ":" + planned.effect_id
                or effect.ref not in operation.effect_refs
                or effect.target_epoch != planned.precondition.target_epoch + 1
                or any(getattr(effect, field) != getattr(planned, field) for field in (
                    "effect_id", "owner", "adapter_ref", "adapter_version", "action",
                    "target_binding_ref", "dependency_ids", "precondition", "desired_postcondition_digest"))):
            return None
        context = SimpleNamespace(binding=binding, plan=plan, operation=operation,
                                  effect=effect, provider_payload=payload)
        self.refresh_adapter._refresh(context)
        if self.refresh_adapter._history(context, payload) is None:
            return None
        return catalogue_state(payload.prior_entry, payload.prior_projection)

    def _service_for_effect(self, effect, binding):
        profile = profile_for(self.configuration, binding)
        value = next((item for item in profile.services
                      if entry_ref(item.service_ref) == effect.target_binding_ref), None)
        if value is None:
            raise invalid("Catalogue target is not approved for this exact scope.", status=403)
        return value

    def validate_ownership(self, effect, binding):
        value = self._service_for_effect(effect, binding)
        receipt = "ownership:" + content_digest({
            "scope": binding.scope_ref, "service": value.service_ref,
            "configuration": registration_configuration_digest(self.configuration),
        }).removeprefix("sha256:")
        if effect.precondition.ownership_receipt_ref != receipt:
            raise invalid("Catalogue effect lacks the current exact owner receipt.", status=403)

    def prepare(self, binding, principal, key, envelope):
        self.service._create(envelope)
        principal.require("onboarding:plan", binding.scope_ref)
        principal.require(ACTION, binding.scope_ref)
        previous, _, _ = self.service._existing(
            binding.scope_ref, "onboarding:registration-input", principal, key, envelope)
        if previous:
            return self.service.replay_result(previous, RegistrationInput)
        profile = profile_for(self.configuration, binding)
        requested = set(envelope.payload.service_refs)
        if requested - {item.service_ref for item in profile.services}:
            raise invalid("Requested service is not in this application's approved platform profile.", status=403)
        descriptor, data = artifact({
            "application_ref": binding.application_ref, "environment": binding.environment,
            "scope_ref": binding.scope_ref, "configuration_digest": registration_configuration_digest(self.configuration),
            "services": [item.model_dump(mode="json") for item in profile.services if item.service_ref in requested],
        }, schema_ref="schema:platform-registration-input@v1")
        self.repository.put_artifact(binding.scope_ref, descriptor, data)
        inventory = ArtifactInventory(
            **header(descriptor.artifact_ref, binding.scope_ref, actor(principal)),
            artifact=descriptor, required_read_actions=("onboarding:artifact:read", ACTION),
        )
        existing = self.repository.get(binding.scope_ref, "artifact", descriptor.artifact_ref, ArtifactInventory)
        if existing is not None and existing.artifact != descriptor:
            raise invalid("Approved registration artifact inventory differs.", status=409)
        # A deployment-approved platform metadata source, not application CI.
        source = SourceBinding(
            repository_ref=profile.allocation_policy.permitted_repository_refs[0],
            revision=profile.source_revision, source_artifact=descriptor,
            source_policy_ref=profile.allocation_policy.source_policy_ref,
            sdk_release_ref=profile.sdk_release_ref,
        )
        result = RegistrationInput(
            **header("registration-input:" + str(uuid4()), binding.scope_ref, actor(principal)),
            subject=BootstrapInputBundleRef(
                kind="bootstrap-input-bundle", input_artifact=descriptor, approved_source_binding=source,
                quarantine_policy_ref=profile.allocation_policy.policy_ref,
            ),
            service_refs=tuple(sorted(requested)), configuration_digest=registration_configuration_digest(self.configuration),
        )
        writes = (Write(binding.scope_ref, "registration-input", result.ref, result),)
        if existing is None:
            writes += (Write(binding.scope_ref, "artifact", inventory.ref, inventory),)
        return self.service._commit(binding.scope_ref, "onboarding:registration-input",
                                    principal, key, envelope, writes, "registration-input", result)

    def plan(self, payload, binding, principal):
        principal.require(ACTION, binding.scope_ref)
        if payload.allow_removals or payload.allow_replacements or payload.purpose != "bootstrap":
            raise invalid("Catalogue registration cannot remove, replace or activate resources.", status=403)
        profile = profile_for(self.configuration, binding)
        subject = payload.subject
        inventory = self.service.record(binding, "artifact", subject.input_artifact.artifact_ref, ArtifactInventory)
        if (inventory.artifact != subject.input_artifact
                or subject.approved_source_binding.source_artifact != inventory.artifact
                or subject.approved_source_binding.source_policy_ref != binding.source_policy_ref
                or subject.approved_source_binding.repository_ref != profile.allocation_policy.permitted_repository_refs[0]
                or subject.approved_source_binding.revision != profile.source_revision
                or subject.approved_source_binding.sdk_release_ref != profile.sdk_release_ref
                or subject.quarantine_policy_ref != profile.allocation_policy.policy_ref
                or subject.declared_output_refs):
            raise invalid("Bootstrap source differs from the approved platform registration input.", status=409)
        from aigp_console_api.onboarding.canonical import parse_finite_json
        value = parse_finite_json(self.repository.get_artifact(binding.scope_ref, inventory.artifact))
        expected_profile = {"application_ref": binding.application_ref, "environment": binding.environment,
                            "scope_ref": binding.scope_ref, "configuration_digest": registration_configuration_digest(self.configuration)}
        if not isinstance(value, dict) or set(value) != {*expected_profile, "services"} \
                or any(value.get(key) != expected for key, expected in expected_profile.items()):
            raise invalid("Bootstrap metadata belongs to another approved profile.", status=409)
        services = tuple(ApprovedService.model_validate(item) for item in value["services"])
        if not services or len({item.service_ref for item in services}) != len(services) \
                or any(item not in profile.services for item in services):
            raise invalid("Bootstrap services differ from the approved profile.", status=409)
        effects, checks, read_set = [], [], []
        for position, service in enumerate(services):
            entry = RegistrationPayload(application_ref=binding.application_ref,
                                        environment=binding.environment, scope_ref=binding.scope_ref,
                                        service=service, configuration_digest=registration_configuration_digest(self.configuration))
            target = entry_ref(service.service_ref)
            current = self.repository.get(binding.scope_ref, ENTRY_KIND, target, RegisteredService)
            is_refresh = current is not None and current.content_digest != content_digest(entry)
            kind, adapter_ref, check_id = "platform-catalogue-registration", ADAPTER, CHECK
            subject_refs = ()
            if is_refresh:
                projection = self.repository.get(binding.scope_ref, "service", target, ServiceProjection)
                if projection is None:
                    raise invalid("A catalogue refresh requires its exact existing projection.", status=409)
                entry = RegistrationRefreshPayload(**entry.model_dump(mode="json"),
                    prior_entry=current, prior_projection=projection)
                validate_refresh_identity(entry, binding)
                kind, adapter_ref, check_id = REFRESH_KIND, REFRESH_ADAPTER, REFRESH_CHECK
                descriptor, data = artifact(entry, schema_ref="schema:platform-catalogue-refresh@v1")
                self.repository.put_artifact(binding.scope_ref, descriptor, data)
                state = catalogue_state(current, projection)
                read_set.append(ReadSetSubject(
                    subject_ref=descriptor.artifact_ref, subject_kind=REFRESH_READ_SET,
                    logical_revision=state.revision, digest=state.digest, provider_version=state.provider_version,
                    observed_at=datetime.now(UTC), invalidation_rule_ref="rule:exact-reviewed-catalogue-transition"))
                subject_refs = (descriptor.artifact_ref,)
                inventory = ArtifactInventory(
                    **header(descriptor.artifact_ref, binding.scope_ref, actor(principal)),
                    artifact=descriptor, required_read_actions=("onboarding:artifact:read", ACTION))
                previous = self.repository.get(binding.scope_ref, "artifact", inventory.ref, ArtifactInventory)
                if previous is None:
                    self.repository.insert(binding.scope_ref, "artifact", inventory.ref, inventory)
                elif previous.artifact != descriptor:
                    raise invalid("Catalogue refresh inventory changed.", status=409)
            else:
                descriptor, data = artifact(entry, schema_ref="schema:platform-catalogue-entry@v1")
            self.repository.put_artifact(binding.scope_ref, descriptor, data)
            desired = content_digest(entry.desired_entry()) if is_refresh else content_digest(entry)
            fence_key = "target-fence:" + hashlib.sha256(
                catalogue_target(binding.scope_ref, service.service_ref).encode()).hexdigest()
            fence = self.repository.get(TARGET_SCOPE, "target", fence_key, TargetFence)
            effects.append(PlannedEffect(
                effect_id=f"register-{position:03d}", owner="registry", adapter_ref=adapter_ref,
                adapter_version="1", action=ACTION, target_binding_ref=target,
                payload=EffectPayloadRef(kind=kind,
                                        owner_schema_ref=descriptor.schema_ref, owner_schema_version="1",
                                        input_artifact=descriptor),
                precondition=EffectPrecondition(
                    ownership_receipt_ref="ownership:" + content_digest({
                        "scope": binding.scope_ref, "service": service.service_ref,
                        "configuration": registration_configuration_digest(self.configuration),
                    }).removeprefix("sha256:"),
                    required_grant_actions=(ACTION,), target_epoch=0 if fence is None else fence.epoch,
                    conflict_policy_ref="rule:exact-scoped-catalogue-entry",
                    read_set_subject_refs=subject_refs,
                ), desired_postcondition_digest=desired,
            ))
            checks.append(VerificationRequirement(
                check_id=check_id, check_version="1", owner="registry", subject_binding_ref=target,
                subject_digest=desired, freshness_policy_ref="freshness:five-minutes",
                evidence_schema_ref=("schema:platform-catalogue-refresh-readback@v1" if is_refresh
                                     else "schema:platform-catalogue-readback@v1"),
                verification_adapter_ref=adapter_ref,
            ))
        return PlanPreview(
            read_set=(*read_set, ReadSetSubject(subject_ref=binding.ref, subject_kind="environment-binding",
                                     logical_revision=binding.revision, observed_at=datetime.now(UTC),
                                     invalidation_rule_ref="rule:exact-environment-binding-revision"),),
            effects=tuple(effects), verification_requirements=tuple(checks),
            compensation_policy=CompensationPolicy(
                mode="separately_approved", expected_postcondition_rule_ref="rule:retain-owned-catalogue-evidence"),
        )


def register_platform_registration_routes(app, service):
    prefix = "/v1/onboarding/applications/{application_ref}/environments/{environment}"

    @app.post(prefix + "/registration-inputs", response_model=RegistrationInput, status_code=201)
    def prepare_registration(application_ref: str, environment: str,
                             body: MutationEnvelope[RegistrationInputPayload],
                             principal: Principal, idempotency_key: Key):
        binding = service.resolve_scope(application_ref, environment, principal, action="onboarding:plan")
        composition = getattr(service, "platform_registration", None)
        if composition is None:
            raise invalid("Approved platform registration is not configured.",
                          "registration_profile_unavailable", 503)
        return composition.prepare(binding, principal, idempotency_key, body)

    @app.get(prefix + "/registered-services", response_model=OnboardingPage[RegisteredService])
    def registered_services(application_ref: str, environment: str, principal: Principal,
                            limit: int = Query(default=25, ge=1, le=100), cursor: str | None = None):
        binding = service.resolve_scope(application_ref, environment, principal)
        principal.require("registry:read", binding.scope_ref)
        return service.page(principal, binding.scope_ref, ENTRY_KIND, RegisteredService, limit=limit, cursor=cursor)

    @app.get(prefix + "/registered-service-history", response_model=OnboardingPage[CatalogueRefreshHistory])
    def registered_service_history(application_ref: str, environment: str, principal: Principal,
                                   limit: int = Query(default=25, ge=1, le=100), cursor: str | None = None):
        binding = service.resolve_scope(application_ref, environment, principal)
        principal.require("registry:read", binding.scope_ref)
        return service.page(principal, binding.scope_ref, REFRESH_HISTORY,
                            CatalogueRefreshHistory, limit=limit, cursor=cursor)

    @app.get(prefix + "/registration-profile", response_model=ApprovedRegistrationProfile)
    def registration_profile(application_ref: str, environment: str, principal: Principal):
        binding = service.resolve_scope(application_ref, environment, principal)
        principal.require("registry:read", binding.scope_ref)
        composition = getattr(service, "platform_registration", None)
        if composition is None:
            raise invalid("Approved platform registration is not configured.",
                          "registration_profile_unavailable", 503)
        return profile_for(composition.configuration, binding)

    @app.get(prefix + "/workspace-metadata", response_model=ApplicationWorkspaceMetadata)
    def workspace_metadata(application_ref: str, environment: str, principal: Principal):
        binding = service.resolve_scope(application_ref, environment, principal)
        if binding.workspace_metadata is None:
            raise invalid("This legacy allocation has no published public workspace labels.",
                          "workspace_metadata_unavailable", 404)
        return binding.workspace_metadata

    @app.get(prefix + "/runtime-observations", response_model=OnboardingPage[RuntimeInfrastructureEvidence])
    def runtime_observations(application_ref: str, environment: str, principal: Principal):
        binding = service.resolve_scope(application_ref, environment, principal)
        principal.require("health:read", binding.scope_ref)
        principal.require("observability:read", binding.scope_ref)
        provider = getattr(service, "runtime_observation_provider", None)
        if provider is None:
            return {"items": (), "next_cursor": None}
        # The provider's deployment-approved exact scoped inventory is filtered
        # before any native request; no caller ARN, global discovery or table scan.
        values = tuple(value for value in provider.bindings.values()
                       if (value.application_ref, value.environment, value.scope_ref)
                       == (binding.application_ref, binding.environment, binding.scope_ref))
        if len(values) > 8:
            raise invalid("Approved runtime observation inventory exceeds the bounded request.",
                          "runtime_observation_inventory_limit", 503)
        from aigp_console_api.onboarding.observations import collect_runtime_observations

        items = collect_runtime_observations(provider, values,
            application_ref=binding.application_ref, environment=binding.environment,
            scope_ref=binding.scope_ref)
        return {"items": items, "next_cursor": None}
