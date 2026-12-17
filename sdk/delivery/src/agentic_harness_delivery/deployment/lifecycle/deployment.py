"""Generic desired-state deployment execution."""

from __future__ import annotations

from collections.abc import Callable
from datetime import UTC, datetime
from typing import Protocol, runtime_checkable

from agentic_harness_delivery.deployment.console import StepError
from agentic_harness_delivery.deployment.contracts import (
    DeploymentPlan,
    LifecycleAction,
    LifecycleEvidence,
    LifecycleStatus,
    PlanResult,
    PlanStep,
    StepResult,
)
from agentic_harness_delivery.deployment.contracts.review import (
    DeploymentReviewReceipt,
    ReadinessReport,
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
)
from agentic_harness_delivery.deployment.integrations.preflight import StepPreflightPort
from agentic_harness_delivery.deployment.integrations.review import (
    ProviderPreviewPort,
    ReadinessPort,
)
from agentic_harness_delivery.deployment.planning import plan_digest
from agentic_harness_delivery.deployment.planning.approval import validate_approval_scope
from agentic_harness_delivery.deployment.planning.review import (
    REVIEW_BINDING_KEY,
    REVIEW_INTENT_KEY,
    preview_digest,
    validate_readiness,
    validate_reviewed_plan,
)
from agentic_harness_delivery.deployment.profiles import LifecycleProfile, local_profile


@runtime_checkable
class DeploymentExecutor(Protocol):
    """Host/provider adapter for one deployment step."""

    def execute(self, step: PlanStep, context: AuthorizationContext) -> tuple[str, ...]: ...


@runtime_checkable
class ReviewedDeploymentExecutor(Protocol):
    """Check authority after adapter reads, immediately before provider mutation."""

    def execute_prepared(
        self,
        step: PlanStep,
        context: AuthorizationContext,
        *,
        before_mutation: Callable[[], None],
    ) -> tuple[str, ...]: ...


class DeploymentEngine:
    """Execute an immutable deployment plan through injected provider mechanics."""

    def __init__(
        self,
        executor: DeploymentExecutor,
        *,
        profile: LifecycleProfile | None = None,
        authorizer: LifecycleAuthorizer | None = None,
        evidence: EvidencePort | None = None,
        health: HealthDrainPort | None = None,
        approval: ApprovalPort | None = None,
        config: ConfigReferencePort | None = None,
        iam: IamLifecyclePort | None = None,
        review: DeploymentReviewReceipt | None = None,
        preview: ProviderPreviewPort | None = None,
        readiness: ReadinessPort | None = None,
        preflight: StepPreflightPort | None = None,
        clock: Callable[[], datetime] = lambda: datetime.now(UTC),
    ) -> None:
        self._executor = executor
        self._profile = profile or local_profile()
        self._authorizer = authorizer or AllowAllAuthorizer()
        self._evidence = evidence or NullEvidenceSink()
        self._health = health or NullHealthDrain()
        self._approval = approval
        self._config = config
        self._iam = iam
        self._review = review
        self._preview = preview
        self._readiness = readiness
        self._preflight = preflight
        self._clock = clock

    def execute(self, plan: DeploymentPlan, context: AuthorizationContext) -> PlanResult:
        self._profile.validate(
            authorizer=self._authorizer,
            evidence=self._evidence,
            health=self._health,
            approval=self._approval,
            config=self._config,
            iam=self._iam,
            traffic=None,
        )
        digest = plan_digest(plan)
        reviewed = (
            self._profile.require_review
            or self._review is not None
            or REVIEW_BINDING_KEY in plan.metadata
            or REVIEW_INTENT_KEY in plan.metadata
        )
        if reviewed:
            if self._review is None or self._preview is None or self._approval is None:
                raise StepError(
                    "reviewed deployment requires receipt, preview, and approval ports",
                    "compose the prepared receipt and governed execution adapters",
                )
            if not isinstance(self._executor, ReviewedDeploymentExecutor):
                raise StepError(
                    "reviewed deployment requires an executor with a mutation checkpoint",
                    "implement execute_prepared and invoke before_mutation before every write",
                )
            validate_reviewed_plan(plan, self._review, now=self._clock())
            if (
                any(check.recheck_before_each_step for check in self._review.intent.requirements)
                and self._readiness is None
            ):
                raise StepError(
                    "reviewed deployment requires readiness rechecks",
                    "inject capability-owned readiness probes",
                )
            target = self._review.intent.target
            if (
                target.environment != context.environment
                or target.principal_ref != context.principal_arn
            ):
                raise StepError(
                    "execution context does not match the reviewed target",
                    "authenticate the reviewed executor and environment",
                )
        approval = None
        if self._approval is not None:
            approval = self._approval.verify(plan, digest, context)
            validate_approval_scope(plan, digest, context, approval, now=self._clock())
        approval_request_id = approval.cloudtrail_request_id if approval else None
        results: list[StepResult] = []
        for step in plan.steps:
            if not self._authorizer.authorize(step.action, step.resource, context):
                self._evidence.emit(
                    LifecycleEvidence.now(
                        plan_id=plan.plan_id,
                        plan_digest=digest,
                        step_id=step.step_id,
                        action=step.action,
                        resource_ref=step.resource.resource_id,
                        principal_ref=context.principal_ref,
                        principal_arn=context.principal_arn,
                        account_id=context.account_id,
                        environment=context.environment,
                        change_ref=context.change_ref,
                        authentication_request_id=context.authentication_request_id,
                        approval_request_id=approval_request_id,
                        trace_id=context.trace_id,
                        status=LifecycleStatus.FAILED,
                        detail="authorization_denied",
                    )
                )
                raise StepError(
                    f"lifecycle action denied for '{step.resource.resource_id}'",
                    "request an Identity/Policies decision for the exact resource",
                )
            try:
                if step.resource.config_ref is not None and self._config is not None:
                    resolved = self._config.resolve(step.resource.config_ref)
                    if resolved != step.resource.name:
                        raise StepError(
                            f"config reference mismatch for '{step.resource.resource_id}'",
                            "regenerate infrastructure references before lifecycle execution",
                        )
                reports = self._validate_review_step(plan, step) if reviewed else ()

                def before_mutation() -> None:
                    # An adapter may perform more reads before issuing its write.
                    # Authority and readiness must still be valid at that point.
                    now = self._clock()
                    required = (
                        frozenset(step.resource.metadata.get("required_preflight_checks", ()))
                        if step.action is not LifecycleAction.RETAIN
                        else frozenset()
                    )
                    if required and (
                        self._preflight is None or not required <= self._preflight.check_ids
                    ):
                        raise StepError(
                            "deployment requires capability preflight checks",
                            "compose the adapters declared by the resource inventory",
                        )
                    if required and not isinstance(self._executor, ReviewedDeploymentExecutor):
                        raise StepError(
                            "capability preflight requires executor mutation checkpoints",
                            "implement execute_prepared and check before each provider write",
                        )
                    if self._preflight is not None:
                        self._preflight.check(step, context)
                    if approval is not None:
                        validate_approval_scope(plan, digest, context, approval, now=now)
                    if reviewed:
                        assert self._review is not None
                        validate_reviewed_plan(plan, self._review, now=now)
                        by_id = {report.check_id: report for report in reports}
                        for requirement in self._review.intent.requirements:
                            if requirement.recheck_before_each_step:
                                validate_readiness(
                                    requirement,
                                    by_id[requirement.check_id],
                                    self._review.intent,
                                    now=now,
                                )

                before_mutation()
                if reviewed or (
                    step.action is not LifecycleAction.RETAIN
                    and step.resource.metadata.get("required_preflight_checks")
                ):
                    descriptions = self._executor.execute_prepared(
                        step,
                        context,
                        before_mutation=before_mutation,
                    )
                else:
                    descriptions = self._executor.execute(step, context)
                self._health.ready(step.resource, context)
            except Exception:
                self._evidence.emit(
                    LifecycleEvidence.now(
                        plan_id=plan.plan_id,
                        plan_digest=digest,
                        step_id=step.step_id,
                        action=step.action,
                        resource_ref=step.resource.resource_id,
                        principal_ref=context.principal_ref,
                        principal_arn=context.principal_arn,
                        account_id=context.account_id,
                        environment=context.environment,
                        change_ref=context.change_ref,
                        authentication_request_id=context.authentication_request_id,
                        approval_request_id=approval_request_id,
                        trace_id=context.trace_id,
                        status=LifecycleStatus.FAILED,
                        detail="deployment_failed",
                    )
                )
                raise
            results.append(
                StepResult(
                    step_id=step.step_id,
                    status=LifecycleStatus.SUCCEEDED,
                    removed=descriptions,
                )
            )
            self._evidence.emit(
                LifecycleEvidence.now(
                    plan_id=plan.plan_id,
                    plan_digest=digest,
                    step_id=step.step_id,
                    action=step.action,
                    resource_ref=step.resource.resource_id,
                    principal_ref=context.principal_ref,
                    principal_arn=context.principal_arn,
                    account_id=context.account_id,
                    environment=context.environment,
                    change_ref=context.change_ref,
                    authentication_request_id=context.authentication_request_id,
                    approval_request_id=approval_request_id,
                    trace_id=context.trace_id,
                    status=LifecycleStatus.SUCCEEDED,
                )
            )
        return PlanResult(plan.plan_id, LifecycleStatus.SUCCEEDED, tuple(results))

    def _validate_review_step(
        self, plan: DeploymentPlan, step: PlanStep
    ) -> tuple[ReadinessReport, ...]:
        """Compare fresh adapter facts with approved evidence; never prepare again."""
        assert self._review is not None and self._preview is not None
        validate_reviewed_plan(plan, self._review, now=self._clock())
        intent = self._review.intent
        if self._preview.observe_target() != intent.target:
            raise StepError(
                "authenticated provider session differs from the reviewed target",
                "authenticate the exact reviewed provider scope",
            )
        reports: list[ReadinessReport] = []
        for requirement in intent.requirements:
            if requirement.recheck_before_each_step:
                assert self._readiness is not None
                report = self._readiness.check(requirement, intent.target, now=self._clock())
                validate_readiness(requirement, report, intent, now=self._clock())
                reports.append(report)
        prepared = next(item for item in self._review.previews if item.step_id == step.step_id)
        started_at = self._clock()
        observed = self._preview.inspect(step, prepared, now=started_at)
        if (
            preview_digest(observed) != preview_digest(prepared)
            or not started_at <= observed.observed_at <= self._clock()
        ):
            raise StepError(
                "provider baseline or prepared operation changed after review",
                "prepare a new review and obtain a new approval",
            )
        return tuple(reports)
