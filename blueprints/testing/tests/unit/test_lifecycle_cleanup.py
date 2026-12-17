"""Tests for fail-closed delegation to Deployment-owned teardown."""

import pytest

from agentic_harness_delivery.deployment import (
    DeploymentPlan,
    LifecycleStatus,
    PlanResult,
    TeardownMode,
    TeardownPlan,
)
from agentic_harness_testing.contracts import ResourceManifest
from agentic_harness_testing.lifecycle import CleanupCoordinator, CleanupDeniedError, CleanupPolicy


class _Deployment:
    def __init__(self) -> None:
        self.teardown_plans: list[TeardownPlan] = []
        self.verified: list[ResourceManifest] = []

    def apply(self, plan: DeploymentPlan) -> PlanResult:
        raise AssertionError("cleanup must not call deployment apply")

    def teardown(self, plan: TeardownPlan) -> PlanResult:
        self.teardown_plans.append(plan)
        return PlanResult(
            plan_id=plan.plan_id,
            status=LifecycleStatus.SUCCEEDED,
            steps=(),
        )

    def verify(self, manifest: ResourceManifest) -> tuple[str, ...]:
        self.verified.append(manifest)
        return ("retained:key",)


def _plan(mode: TeardownMode) -> TeardownPlan:
    return TeardownPlan(
        plan_id=f"cleanup-{mode.value}",
        application_id="test-application",
        mode=mode,
        steps=(),
    )


def test_cleanup_is_denied_by_default_and_delegates_soft_plan_when_enabled() -> None:
    deployment = _Deployment()
    coordinator = CleanupCoordinator(deployment)

    with pytest.raises(CleanupDeniedError, match="disabled"):
        coordinator.teardown(_plan(TeardownMode.SOFT))
    assert deployment.teardown_plans == []

    enabled = CleanupCoordinator(
        deployment,
        policy=CleanupPolicy(allow_cleanup=True),
    )
    result = enabled.teardown(_plan(TeardownMode.SOFT))

    assert result.status is LifecycleStatus.SUCCEEDED
    assert deployment.teardown_plans == [_plan(TeardownMode.SOFT)]


def test_hard_cleanup_requires_a_separate_explicit_grant() -> None:
    deployment = _Deployment()
    coordinator = CleanupCoordinator(
        deployment,
        policy=CleanupPolicy(allow_cleanup=True),
    )

    with pytest.raises(CleanupDeniedError, match="hard cleanup"):
        coordinator.teardown(_plan(TeardownMode.HARD))
    assert deployment.teardown_plans == []

    enabled = CleanupCoordinator(
        deployment,
        policy=CleanupPolicy(
            allow_cleanup=True,
            allow_hard_cleanup=True,
        ),
    )
    enabled.teardown(_plan(TeardownMode.HARD))

    assert deployment.teardown_plans == [_plan(TeardownMode.HARD)]


def test_residual_audit_uses_deployment_verification_port() -> None:
    deployment = _Deployment()
    coordinator = CleanupCoordinator(deployment)
    manifest = ResourceManifest(run_id="run-1")

    residuals = coordinator.residual_audit(manifest)

    assert residuals == ("retained:key",)
    assert deployment.verified == [manifest]
