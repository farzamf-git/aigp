"""Review contracts and existing-engine composition without provider credentials."""

from dataclasses import replace
from datetime import UTC, datetime, timedelta

import pytest
from pydantic import ValidationError

from agentic_harness_delivery.deployment import (
    AuthorizationContext,
    ChangeApprovalEvidence,
    DeploymentEngine,
    DeploymentReviewIntent,
    DeploymentReviewReceipt,
    DeploymentTarget,
    PreviewEffect,
    ProviderPreview,
    ReadinessReport,
    ReadinessRequirement,
    ResourceInventory,
    ResourceKind,
    ResourceRef,
    ReviewReference,
    StepError,
    bind_review_intent,
    bind_review_receipt,
    build_deployment_plan,
    plan_digest,
    reviewed_profile,
    validate_reviewed_plan,
)
from agentic_harness_delivery.deployment.planning.review import (
    INPUTS_DIGEST_KEY,
    review_digest,
)

NOW = datetime.now(UTC)
ARN = "arn:aws:iam::123456789012:role/deployer"
REFERENCE = ReviewReference(ref="immutable:example@1", digest="a" * 64)
CONTEXT = AuthorizationContext(
    principal_ref="principal:deployer",
    principal_arn=ARN,
    account_id="123456789012",
    environment="test",
    change_ref="change:1",
    authentication_request_id="auth:1",
    trace_id="trace:1",
    workload_ref="workload:1",
)
# New review contracts have no mandatory AWS fields or dependencies on clients.
TARGET = DeploymentTarget(
    provider="example-provider",
    scope_ref="tenant:1",
    environment="test",
    regions=("region-one",),
    principal_ref=ARN,
)


def objects(*, requirements=(), effects=(), steps=1):
    inventory = ResourceInventory(
        application_id="example",
        resources=tuple(
            ResourceRef(
                resource_id=f"service{i}",
                kind=ResourceKind.CUSTOM,
                name=f"service-{i}",
                region="region-one",
                metadata={INPUTS_DIGEST_KEY: "b" * 64},
            )
            for i in range(steps)
        ),
    )
    intent = DeploymentReviewIntent(
        release=REFERENCE,
        target=TARGET,
        verification=REFERENCE,
        recovery=REFERENCE,
        requirements=requirements,
    )
    plan = bind_review_intent(build_deployment_plan(inventory), intent)
    previews = tuple(
        ProviderPreview(
            step_id=step.step_id,
            resource_id=step.resource.resource_id,
            target=TARGET,
            adapter_id="example-v1",
            inputs_digest="b" * 64,
            execution_ref=f"operation:{step.step_id}",
            baseline=REFERENCE,
            provider_evidence=REFERENCE,
            observed_at=NOW,
            effects=effects,
        )
        for step in plan.steps
    )
    reports = tuple(
        ReadinessReport(
            check_id=requirement.check_id,
            target=TARGET,
            outcome="passed",
            observed_at=NOW,
            evidence=REFERENCE,
        )
        for requirement in requirements
    )
    receipt = DeploymentReviewReceipt(
        receipt_id="review:1",
        intent_plan_digest=plan_digest(plan),
        application_id=plan.application_id,
        intent=intent,
        previews=previews,
        readiness=reports,
        created_at=NOW,
        expires_at=NOW + timedelta(hours=2),
    )
    return plan, receipt


class Ports:
    def __init__(self, plan, receipt):
        self.plan = plan
        self.receipt = receipt
        self.now = receipt.created_at
        self.executed = []
        self.events = []
        self.observations = 0
        self.checks = []
        self.preview_update = {}
        self.readiness_update = {}
        self.approval_update = {}
        self.observed_target = receipt.intent.target
        self.advance_after_execution = timedelta(0)

    def authorize(self, *_args):
        return True

    def emit(self, event):
        self.events.append(event)

    def ready(self, *_args):
        pass

    def verify(self, plan, digest, context):
        values = dict(
            approval_id="approval:1",
            change_ref=context.change_ref,
            approved_by_principal_arn=ARN,
            executor_principal_arn=ARN,
            plan_digest=digest,
            account_id=context.account_id,
            environment=context.environment,
            application_id=plan.application_id,
            resource_ids=tuple(step.resource.resource_id for step in plan.steps),
            approved_at=NOW - timedelta(seconds=1),
            expires_at=NOW + timedelta(hours=1),
            cloudtrail_request_id="cloudtrail:approval",
            approver_authentication_request_id="auth:approver",
        )
        return ChangeApprovalEvidence(**{**values, **self.approval_update})

    def observe_target(self):
        self.observations += 1
        return self.observed_target

    def inspect(self, _step, prepared, *, now):
        return ProviderPreview.model_validate(
            {
                **prepared.model_dump(),
                "observed_at": now,
                **self.preview_update,
            }
        )

    def check(self, requirement, target, *, now):
        self.checks.append(requirement.check_id)
        return ReadinessReport(
            check_id=requirement.check_id,
            target=target,
            outcome="passed",
            observed_at=now,
            evidence=REFERENCE,
        ).model_copy(update=self.readiness_update)

    def execute(self, step, _context):
        self.executed.append(step.step_id)
        self.now += self.advance_after_execution
        return (step.resource.name,)

    def execute_prepared(self, step, context, *, before_mutation):
        before_mutation()
        return self.execute(step, context)

    def engine(self, *, executor=None, preview=None, **kwargs):
        return DeploymentEngine(
            executor or self,
            profile=reviewed_profile(),
            authorizer=self,
            evidence=self,
            health=self,
            approval=self,
            config=self,
            iam=self,
            review=self.receipt,
            preview=preview or self,
            readiness=self,
            clock=lambda: self.now,
            **kwargs,
        )


def test_receipt_roundtrip_preserves_digest_and_executes_existing_engine(tmp_path):
    intent_plan, receipt = objects()
    path = tmp_path / "receipt.json"
    path.write_text(receipt.model_dump_json())
    restored = DeploymentReviewReceipt.model_validate_json(path.read_text())
    plan = bind_review_receipt(intent_plan, restored, now=NOW)
    assert plan_digest(plan) != plan_digest(intent_plan)
    assert review_digest(restored.model_dump(mode="json")) == review_digest(
        receipt.model_dump(mode="json")
    )
    ports = Ports(plan, restored)
    assert ports.engine().execute(plan, CONTEXT).status == "succeeded"
    assert ports.executed == ["deploy:service0"]
    assert ports.observations == 1
    assert ports.events[0].approval_request_id == "cloudtrail:approval"


def test_local_profile_still_executes_an_unreviewed_plan():
    intent_plan, receipt = objects()
    plain = replace(intent_plan, metadata={})
    ports = Ports(plain, receipt)
    assert DeploymentEngine(ports).execute(plain, CONTEXT).status == "succeeded"


def test_receipt_and_intent_are_immutable_and_reject_unknown_fields():
    _, receipt = objects()
    with pytest.raises(ValidationError):
        receipt.receipt_id = "changed"
    with pytest.raises(ValidationError):
        DeploymentReviewReceipt.model_validate({**receipt.model_dump(), "approval": "yes"})
    with pytest.raises(ValidationError):
        ProviderPreview.model_validate({**receipt.previews[0].model_dump(), "raw_credentials": {}})


def test_digest_is_mapping_order_independent_and_rejects_non_json_values():
    assert review_digest({"a": 1, "b": 2}) == review_digest({"b": 2, "a": 1})
    with pytest.raises(ValueError):
        review_digest({"a": float("nan")})
    with pytest.raises(TypeError):
        review_digest({"a": object()})


@pytest.mark.parametrize("key", ["release", "verification", "recovery"])
def test_material_policy_binding_changes_require_a_new_review(key):
    intent_plan, receipt = objects()
    changed = receipt.intent.model_copy(
        update={
            key: ReviewReference(ref="immutable:other@2", digest="c" * 64),
        }
    )
    tampered = receipt.model_copy(update={"intent": changed})
    with pytest.raises(StepError):
        bind_review_receipt(intent_plan, tampered, now=NOW)


def test_review_binding_has_no_digest_cycle_and_preserves_all_intent_steps():
    intent_plan, receipt = objects()
    plan = bind_review_receipt(intent_plan, receipt, now=NOW)
    assert plan.steps == intent_plan.steps
    assert plan.metadata["deployment_review"]["intent_plan_digest"] == plan_digest(intent_plan)
    validate_reviewed_plan(plan, receipt, now=NOW)
    with pytest.raises(ValueError, match="reserved"):
        bind_review_intent(plan, receipt.intent)
    with pytest.raises(StepError):
        validate_reviewed_plan(replace(plan, metadata=intent_plan.metadata), receipt, now=NOW)


@pytest.mark.parametrize(
    "mutate",
    [
        lambda p: replace(p, application_id="other"),
        lambda p: replace(p, metadata={**p.metadata, "changed": True}),
        lambda p: replace(
            p, steps=(replace(p.steps[0], resource=replace(p.steps[0].resource, name="other")),)
        ),
    ],
)
def test_changed_plan_is_rejected_before_provider_access(mutate):
    intent_plan, receipt = objects()
    plan = bind_review_receipt(intent_plan, receipt, now=NOW)
    ports = Ports(plan, receipt)
    with pytest.raises(StepError):
        ports.engine().execute(mutate(plan), CONTEXT)
    assert ports.observations == 0 and ports.executed == []


@pytest.mark.parametrize(
    "update",
    [
        {"plan_digest": "c" * 64},
        {"application_id": "other"},
        {"environment": "other"},
        {"change_ref": "change:other"},
        {"resource_ids": ("other",)},
        {"executor_principal_arn": "arn:aws:iam::123456789012:role/other"},
    ],
)
def test_wrong_approval_scope_is_independently_rejected(update):
    intent_plan, receipt = objects()
    plan = bind_review_receipt(intent_plan, receipt, now=NOW)
    ports = Ports(plan, receipt)
    ports.approval_update = update
    with pytest.raises(StepError, match="approval scope"):
        ports.engine().execute(plan, CONTEXT)
    assert ports.observations == 0 and ports.executed == []


@pytest.mark.parametrize(
    "effects",
    [
        (PreviewEffect(resource_ref="child:1", action="remove"),),
        (PreviewEffect(resource_ref="child:1", action="modify", replacement=True),),
    ],
)
def test_destructive_effects_require_explicit_intent(effects):
    plan, receipt = objects(effects=effects)
    with pytest.raises(StepError):
        bind_review_receipt(plan, receipt, now=NOW)


@pytest.mark.parametrize(
    "update",
    [
        {"coverage_gaps": ("unknown_custom_effect",)},
        {"resource_id": "other"},
        {"inputs_digest": "c" * 64},
        {"observed_at": NOW + timedelta(seconds=1)},
        {"target": TARGET.model_copy(update={"scope_ref": "tenant:other"})},
    ],
)
def test_incomplete_or_wrong_previews_cannot_be_bound(update):
    plan, receipt = objects()
    tampered = receipt.model_copy(
        update={
            "previews": (receipt.previews[0].model_copy(update=update),),
        }
    )
    with pytest.raises(StepError):
        bind_review_receipt(plan, tampered, now=NOW)


def test_review_metadata_cannot_bypass_review_under_local_profile():
    plan, receipt = objects()
    ports = Ports(plan, receipt)
    with pytest.raises(StepError, match="requires receipt"):
        DeploymentEngine(ports).execute(plan, CONTEXT)
    assert ports.executed == []


def test_expiry_is_revalidated_after_receipt_and_approval_construction():
    intent_plan, receipt = objects()
    plan = bind_review_receipt(intent_plan, receipt, now=NOW)
    ports = Ports(plan, receipt)
    ports.now = NOW + timedelta(hours=3)
    with pytest.raises(StepError):
        ports.engine().execute(plan, CONTEXT)
    assert ports.executed == []


def test_approval_expiry_between_steps_stops_further_mutation():
    intent_plan, receipt = objects(steps=2)
    plan = bind_review_receipt(intent_plan, receipt, now=NOW)
    ports = Ports(plan, receipt)
    ports.advance_after_execution = timedelta(minutes=61)
    with pytest.raises(StepError, match="approval scope"):
        ports.engine().execute(plan, CONTEXT)
    assert ports.executed == ["deploy:service0"]


@pytest.mark.parametrize(
    "update",
    [
        {"baseline": ReviewReference(ref="baseline:changed", digest="c" * 64)},
        {"execution_ref": "operation:replacement"},
        {"provider_evidence": ReviewReference(ref="evidence:changed", digest="c" * 64)},
    ],
)
def test_provider_drift_requires_replanning_not_silent_repreparation(update):
    intent_plan, receipt = objects()
    plan = bind_review_receipt(intent_plan, receipt, now=NOW)
    ports = Ports(plan, receipt)
    ports.preview_update = update
    with pytest.raises(StepError, match="changed after review"):
        ports.engine().execute(plan, CONTEXT)
    assert ports.executed == []


def test_wrong_authenticated_provider_target_stops_execution():
    intent_plan, receipt = objects()
    plan = bind_review_receipt(intent_plan, receipt, now=NOW)
    ports = Ports(plan, receipt)
    ports.observed_target = TARGET.model_copy(update={"scope_ref": "tenant:other"})
    with pytest.raises(StepError, match="authenticated provider"):
        ports.engine().execute(plan, CONTEXT)
    assert ports.executed == []


@pytest.mark.parametrize(
    "update",
    [
        {"outcome": "failed"},
        {"outcome": "error"},
        {"outcome": "skipped"},
        {"observed_at": NOW - timedelta(seconds=60)},
        {"observed_at": NOW + timedelta(seconds=1)},
        {"target": TARGET.model_copy(update={"scope_ref": "tenant:other"})},
    ],
)
def test_volatile_readiness_requires_fresh_passing_evidence(update):
    intent_plan, receipt = objects(
        requirements=(
            ReadinessRequirement(
                check_id="service:quota",
                max_age_seconds=60,
            ),
        )
    )
    plan = bind_review_receipt(intent_plan, receipt, now=NOW)
    ports = Ports(plan, receipt)
    ports.readiness_update = update
    with pytest.raises(StepError, match="readiness"):
        ports.engine().execute(plan, CONTEXT)
    assert ports.executed == []


def test_only_declared_readiness_is_rechecked_for_each_step():
    intent_plan, receipt = objects(
        steps=2,
        requirements=(
            ReadinessRequirement(check_id="needed:quota", max_age_seconds=60),
            ReadinessRequirement(
                check_id="immutable:build", max_age_seconds=60, recheck_before_each_step=False
            ),
        ),
    )
    plan = bind_review_receipt(intent_plan, receipt, now=NOW)
    ports = Ports(plan, receipt)
    ports.engine().execute(plan, CONTEXT)
    assert ports.checks == ["needed:quota", "needed:quota"]


def test_unknown_outcomes_and_duplicate_check_ids_are_invalid():
    _, receipt = objects()
    requirement = ReadinessRequirement(check_id="needed:quota", max_age_seconds=60)
    with pytest.raises(ValidationError):
        DeploymentReviewIntent.model_validate(
            {
                **receipt.intent.model_dump(),
                "requirements": [requirement, requirement],
            }
        )
    with pytest.raises(ValidationError):
        ReadinessReport(
            check_id="needed:quota",
            target=TARGET,
            outcome="unknown",
            observed_at=NOW,
            evidence=REFERENCE,
        )


@pytest.mark.parametrize("delay", [timedelta(hours=1), timedelta(seconds=60)])
def test_adapter_checkpoint_rejects_expiry_during_its_own_inspection(delay):
    intent_plan, receipt = objects(
        requirements=(ReadinessRequirement(check_id="needed:quota", max_age_seconds=60),)
    )
    plan = bind_review_receipt(intent_plan, receipt, now=NOW)
    ports = Ports(plan, receipt)

    class SlowExecutor:
        def execute_prepared(self, step, context, *, before_mutation):
            ports.now += delay
            before_mutation()
            return ports.execute(step, context)

    with pytest.raises(StepError):
        ports.engine(executor=SlowExecutor()).execute(plan, CONTEXT)
    assert ports.executed == []


def test_reviewed_profile_rejects_legacy_executor_before_provider_access():
    intent_plan, receipt = objects()
    plan = bind_review_receipt(intent_plan, receipt, now=NOW)
    ports = Ports(plan, receipt)

    class LegacyExecutor:
        def execute(self, step, context):
            return ports.execute(step, context)

    with pytest.raises(StepError, match="mutation checkpoint"):
        ports.engine(executor=LegacyExecutor()).execute(plan, CONTEXT)
    assert ports.observations == 0 and ports.executed == []


def test_string_booleans_cannot_enable_destructive_policy():
    _, receipt = objects()
    with pytest.raises(ValidationError):
        DeploymentReviewIntent.model_validate(
            {**receipt.intent.model_dump(), "allow_removals": "true"}
        )
