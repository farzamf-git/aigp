"""Governed teardown execution."""

from __future__ import annotations

from agentic_harness_delivery.deployment.cleanup import (
    CleanerRegistry,
    CleanupContext,
    CleanupResult,
    OwnershipGuard,
)
from agentic_harness_delivery.deployment.console import StepError
from agentic_harness_delivery.deployment.contracts import (
    LifecycleAction,
    LifecycleEvidence,
    LifecycleStatus,
    PlanResult,
    ResourceKind,
    StepResult,
    TeardownMode,
    TeardownPlan,
)
from agentic_harness_delivery.deployment.integrations import (
    AllowAllAuthorizer,
    ApprovalPort,
    AuthorizationContext,
    ConfigReferencePort,
    EvidencePort,
    HealthDrainPort,
    IamLifecyclePort,
    LifecycleAuthorizer,
    NullEvidenceSink,
    NullHealthDrain,
    NullTrafficDrain,
    OwnerLifecyclePort,
    TrafficDrainPort,
)
from agentic_harness_delivery.deployment.planning import plan_digest
from agentic_harness_delivery.deployment.profiles import LifecycleProfile, local_profile


class TeardownEngine:
    """Execute an immutable plan through authorized, observable cleanup ports."""

    def __init__(
        self,
        cleaners: CleanerRegistry,
        *,
        profile: LifecycleProfile | None = None,
        authorizer: LifecycleAuthorizer | None = None,
        evidence: EvidencePort | None = None,
        health: HealthDrainPort | None = None,
        approval: ApprovalPort | None = None,
        ownership: OwnershipGuard | None = None,
        iam: IamLifecyclePort | None = None,
        config: ConfigReferencePort | None = None,
        traffic: TrafficDrainPort | None = None,
        owner_ports: dict[str, OwnerLifecyclePort] | None = None,
    ) -> None:
        self._cleaners = cleaners
        self._profile = profile or local_profile()
        self._authorizer = authorizer or AllowAllAuthorizer()
        self._evidence = evidence or NullEvidenceSink()
        self._health = health or NullHealthDrain()
        self._approval = approval
        self._ownership = ownership
        self._iam = iam
        self._config = config
        self._traffic = traffic or NullTrafficDrain()
        self._owner_ports = dict(owner_ports or {})
        self._approval_request_id: str | None = None

    def execute(
        self,
        plan: TeardownPlan,
        context: AuthorizationContext,
        *,
        protected_kms_keys: set[str] | None = None,
    ) -> PlanResult:
        """Execute in plan order; fail closed before provider access."""
        self._profile.validate(
            authorizer=self._authorizer,
            evidence=self._evidence,
            health=self._health,
            approval=self._approval,
            config=self._config,
            iam=self._iam,
            traffic=self._traffic,
        )
        digest = plan_digest(plan)
        if self._profile.require_authenticated_principal:
            if context.account_id != str(plan.metadata.get("account_id", "")):
                raise StepError(
                    "authenticated principal account does not match the plan",
                    "rebuild the plan for the authenticated AWS account",
                )
            if context.environment != str(plan.metadata.get("environment", "")):
                raise StepError(
                    "authenticated principal environment does not match the plan",
                    "rebuild and reapprove the plan for this environment",
                )
        if self._approval is not None:
            approval = self._approval.verify(plan, digest, context)
            self._approval_request_id = approval.cloudtrail_request_id

        # Validate every integration and immutable reference before mutation.
        for step in plan.steps:
            resource = step.resource
            barrier_request_ids: list[str] = []
            owner = str(resource.metadata.get("lifecycle_owner", ""))
            if owner and owner not in self._owner_ports:
                raise StepError(
                    f"resource '{resource.resource_id}' requires owner lifecycle port '{owner}'",
                    "compose the owner capability adapter before executing the plan",
                )
            if resource.config_ref is not None and self._config is not None:
                resolved = self._config.resolve(resource.config_ref)
                if resolved != resource.name:
                    raise StepError(
                        f"config reference mismatch for '{resource.resource_id}'",
                        "regenerate infrastructure references before lifecycle execution",
                    )
            if resource.kind is not ResourceKind.IAM_ROLE and not owner:
                self._cleaners.cleaner_for(resource.kind)

        results: list[StepResult] = []
        cleanup_context = CleanupContext(
            authorization=context,
            hard=plan.mode is TeardownMode.HARD,
            protected_kms_keys=frozenset(protected_kms_keys or set()),
        )
        for step in plan.steps:
            resource = step.resource
            if not self._authorizer.authorize(step.action, resource, context):
                self._emit(
                    plan,
                    digest,
                    step.step_id,
                    resource.resource_id,
                    context,
                    LifecycleStatus.FAILED,
                    "authorization_denied",
                )
                raise StepError(
                    f"lifecycle action denied for '{resource.resource_id}'",
                    "request an Identity/Policies decision for the exact plan digest and resource",
                )
            try:
                if self._ownership is not None and bool(resource.metadata.get("guard_name")):
                    self._ownership.verify(resource)
                if (
                    resource.kind is ResourceKind.IAM_ROLE
                    and self._profile.require_iam_port
                    and self._iam is None
                ):
                    raise StepError(
                        "governed IAM cleanup requires the IAM capability port",
                        "inject IamLifecyclePort; Deployment must not own IAM policy semantics",
                    )
                if resource.requires_drain:
                    self._health.drain(resource, context)
                    self._authorize_auxiliary(
                        plan,
                        digest,
                        step.step_id,
                        resource,
                        context,
                        LifecycleAction.WITHDRAW_ROUTING,
                    )
                    barrier_request_ids.extend(
                        self._require_barrier(
                            self._traffic.withdraw_routing(resource, context),
                            resource.resource_id,
                            "routing withdrawal",
                        )
                    )
                    self._authorize_auxiliary(
                        plan,
                        digest,
                        step.step_id,
                        resource,
                        context,
                        LifecycleAction.DRAIN_SESSIONS,
                    )
                    barrier_request_ids.extend(
                        self._require_barrier(
                            self._traffic.drain_sessions(resource, context),
                            resource.resource_id,
                            "session drain",
                        )
                    )
                    self._authorize_auxiliary(
                        plan,
                        digest,
                        step.step_id,
                        resource,
                        context,
                        LifecycleAction.WAIT_IN_FLIGHT,
                    )
                    barrier_request_ids.extend(
                        self._require_barrier(
                            self._traffic.await_zero_in_flight(resource, context),
                            resource.resource_id,
                            "zero in-flight",
                        )
                    )
                if bool(resource.metadata.get("disable_deletion_protection")):
                    self._authorize_auxiliary(
                        plan,
                        digest,
                        step.step_id,
                        resource,
                        context,
                        LifecycleAction.DISABLE_PROTECTION,
                    )
                if resource.kind is ResourceKind.IAM_ROLE and self._iam is not None:
                    cleanup = CleanupResult(
                        self._iam.delete_role(resource.name, resource.region, context)
                    )
                elif owner := str(resource.metadata.get("lifecycle_owner", "")):
                    cleanup = self._owner_ports[owner].clean(resource, cleanup_context)
                else:
                    cleanup = self._cleaners.cleaner_for(resource.kind).clean(
                        resource,
                        cleanup_context,
                    )
            except Exception as exc:
                self._emit(
                    plan,
                    digest,
                    step.step_id,
                    resource.resource_id,
                    context,
                    LifecycleStatus.FAILED,
                    "teardown_failed",
                    tuple(barrier_request_ids) + tuple(getattr(exc, "provider_request_ids", ())),
                    int(getattr(exc, "poll_attempts", 0)),
                )
                raise
            result = StepResult(
                step_id=step.step_id,
                status=LifecycleStatus.SUCCEEDED,
                removed=cleanup.descriptions,
            )
            results.append(result)
            self._emit(
                plan,
                digest,
                step.step_id,
                resource.resource_id,
                context,
                LifecycleStatus.SUCCEEDED,
                None,
                tuple(barrier_request_ids) + cleanup.provider_request_ids,
                cleanup.poll_attempts,
            )
        return PlanResult(
            plan_id=plan.plan_id,
            status=LifecycleStatus.SUCCEEDED,
            steps=tuple(results),
        )

    def _emit(
        self,
        plan: TeardownPlan,
        digest: str,
        step_id: str,
        resource_ref: str,
        context: AuthorizationContext,
        status: LifecycleStatus,
        detail: str | None,
        provider_request_ids: tuple[str, ...] = (),
        poll_attempts: int = 0,
    ) -> None:
        resource = next(step.resource for step in plan.steps if step.step_id == step_id)
        self._evidence.emit(
            LifecycleEvidence.now(
                plan_id=plan.plan_id,
                plan_digest=digest,
                step_id=step_id,
                action=next(step.action for step in plan.steps if step.step_id == step_id),
                resource_ref=resource_ref,
                principal_ref=context.principal_ref,
                principal_arn=context.principal_arn,
                account_id=context.account_id,
                environment=context.environment,
                change_ref=context.change_ref,
                authentication_request_id=context.authentication_request_id,
                approval_request_id=self._approval_request_id,
                trace_id=context.trace_id,
                status=status,
                detail=detail,
                provider_request_ids=provider_request_ids,
                poll_attempts=poll_attempts,
                runtime_platform_version=_optional_metadata(resource, "current_platform_version"),
                runtime_compute_type=_optional_metadata(resource, "compute_type"),
                capacity_provider_ref=_optional_metadata(resource, "capacity_provider_id"),
            )
        )

    def _authorize_auxiliary(
        self,
        plan: TeardownPlan,
        digest: str,
        step_id: str,
        resource,
        context: AuthorizationContext,
        action: LifecycleAction,
    ) -> None:
        if self._authorizer.authorize(action, resource, context):
            return
        self._evidence.emit(
            LifecycleEvidence.now(
                plan_id=plan.plan_id,
                plan_digest=digest,
                step_id=step_id,
                action=action,
                resource_ref=resource.resource_id,
                principal_ref=context.principal_ref,
                principal_arn=context.principal_arn,
                account_id=context.account_id,
                environment=context.environment,
                change_ref=context.change_ref,
                authentication_request_id=context.authentication_request_id,
                approval_request_id=self._approval_request_id,
                trace_id=context.trace_id,
                status=LifecycleStatus.FAILED,
                detail="authorization_denied",
                runtime_platform_version=_optional_metadata(resource, "current_platform_version"),
                runtime_compute_type=_optional_metadata(resource, "compute_type"),
                capacity_provider_ref=_optional_metadata(resource, "capacity_provider_id"),
            )
        )
        raise StepError(
            f"lifecycle action '{action.value}' denied for '{resource.resource_id}'",
            "approve the exact auxiliary lifecycle action before mutation",
        )

    @staticmethod
    def _require_barrier(result, resource_ref: str, label: str) -> tuple[str, ...]:
        if not result.complete:
            raise StepError(
                f"{label} was not confirmed for '{resource_ref}'",
                "owner lifecycle evidence must prove the barrier before deletion",
            )
        return result.provider_request_ids


def _optional_metadata(resource, key: str) -> str | None:
    value = str(resource.metadata.get(key, "")).strip()
    return value or None
