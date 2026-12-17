"""Explicit cleanup delegation to Deployment-owned lifecycle plans."""

from __future__ import annotations

from dataclasses import dataclass

from agentic_harness_delivery.deployment import PlanResult, TeardownMode, TeardownPlan
from agentic_harness_testing.contracts import DeploymentPort, ResourceManifest


class CleanupDeniedError(RuntimeError):
    """Raised before a teardown request that policy does not explicitly allow."""


@dataclass(frozen=True, slots=True)
class CleanupPolicy:
    """Testing-side permission to invoke Deployment's teardown engine."""

    allow_cleanup: bool = False
    allow_hard_cleanup: bool = False


class CleanupCoordinator:
    """Gate teardown and residual audit without reimplementing Deployment.

    Resource ordering, ownership, draining, provider execution, rollback, and
    teardown semantics remain exclusively owned by ``agentic-deployment``.
    """

    def __init__(
        self,
        deployment: DeploymentPort,
        *,
        policy: CleanupPolicy | None = None,
    ) -> None:
        self._deployment = deployment
        self._policy = policy or CleanupPolicy()

    def teardown(self, plan: TeardownPlan) -> PlanResult:
        """Delegate one already-built immutable teardown plan."""

        if not self._policy.allow_cleanup:
            raise CleanupDeniedError("cleanup is disabled by testing policy")
        if plan.mode is TeardownMode.HARD and not self._policy.allow_hard_cleanup:
            raise CleanupDeniedError("hard cleanup is disabled by testing policy")
        return self._deployment.teardown(plan)

    def residual_audit(self, manifest: ResourceManifest) -> tuple[str, ...]:
        """Delegate exact-reference residual verification without discovery."""

        return self._deployment.verify(manifest)
