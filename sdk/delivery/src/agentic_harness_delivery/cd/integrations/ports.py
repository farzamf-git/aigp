"""Injected ports used by the governed promotion coordinator.

Concrete adapters may use CodePipeline, CodeBuild, CloudFormation,
AgentCore Runtime, the reusable ``agentic-deployment`` library, or test fakes.
The CD package depends only on these behavioral contracts and never imports an
AWS SDK.
"""

from __future__ import annotations

from datetime import datetime
from typing import Protocol

from agentic_harness_delivery.cd.contracts.models import (
    CandidateDeployment,
    EnvironmentPolicy,
    GateEvidence,
    GateRequirement,
    ObservationEvidence,
    PromotionContext,
    PromotionEvidence,
    PromotionRequest,
    RollbackPoint,
    SignedReleaseReference,
    StateTransition,
)


class ReleaseVerifier(Protocol):
    """Verify signed release provenance and referenced evidence bytes.

    When a certification-suite binding is present, the adapter verifies the
    platform, adopter, and evaluation evidence objects against their declared
    digests. The CD policy separately proves that the signed tuple identifies
    the same source revision and release artifacts.
    """

    def verify(
        self,
        release: SignedReleaseReference,
        policy: EnvironmentPolicy,
    ) -> PromotionEvidence:
        """Return release-verification evidence."""


class PromotionAuthorizer(Protocol):
    """Authorize the principal, release, source, and target environment."""

    def authorize(
        self,
        request: PromotionRequest,
        policy: EnvironmentPolicy,
    ) -> PromotionEvidence:
        """Return authorization evidence."""


class PromotionGateEvaluator(Protocol):
    """Evaluate named contract, policy, evaluation, health, or budget gates."""

    def evaluate(
        self,
        requirement: GateRequirement,
        context: PromotionContext,
    ) -> GateEvidence:
        """Return evidence for exactly ``requirement``."""


class CandidateDeploymentPort(Protocol):
    """Deployment mechanics consumed by CD policy orchestration.

    An AWS adapter normally composes ``agentic-deployment`` for CloudFormation,
    ECR, runtime, and gateway mechanics. Implementations must be idempotent for
    the request's ``promotion_id``. When policy requires exact artifact
    binding, ``deploy_candidate`` reports every applied immutable reference and
    digest in ``CandidateDeployment.applied_artifacts``.

    A possibly accepted, unconfirmed mutation must raise
    ``UncertainDeploymentEffect`` after persisting its recovery identity.
    Automatic compensation then stops until an independently authorized
    operation proves the effect's actual outcome. Rollback adapters must check
    current target ownership/epoch and the operation's exact postimage before
    restoring; an old rollback point is not authority to overwrite newer work.
    """

    def capture_rollback_point(
        self,
        request: PromotionRequest,
        policy: EnvironmentPolicy,
    ) -> RollbackPoint:
        """Capture the exact state that rollback must restore."""

    def deploy_candidate(
        self,
        request: PromotionRequest,
        policy: EnvironmentPolicy,
    ) -> CandidateDeployment:
        """Deploy, but do not make stable, the immutable candidate."""

    def promote_candidate(
        self,
        request: PromotionRequest,
        candidate: CandidateDeployment,
        policy: EnvironmentPolicy,
    ) -> PromotionEvidence:
        """Atomically direct stable traffic/references to the candidate."""

    def finalize(
        self,
        request: PromotionRequest,
        candidate: CandidateDeployment,
        policy: EnvironmentPolicy,
    ) -> PromotionEvidence:
        """Finalize a healthy promotion while retaining policy-required history."""

    def rollback(
        self,
        request: PromotionRequest,
        rollback_point: RollbackPoint,
        candidate: CandidateDeployment | None,
        policy: EnvironmentPolicy,
    ) -> PromotionEvidence:
        """Restore the rollback point after any possibly mutating fault."""


class CandidateObserver(Protocol):
    """Observe health, alarms, evaluation, and other quality signals."""

    def observe(
        self,
        request: PromotionRequest,
        candidate: CandidateDeployment,
        policy: EnvironmentPolicy,
    ) -> ObservationEvidence:
        """Return aggregate evidence for the configured bounded window."""


class PromotionRecorder(Protocol):
    """Optional sink for durable audit/telemetry mirroring."""

    def record_evidence(self, request: PromotionRequest, evidence: PromotionEvidence) -> None:
        """Record evidence without changing the promotion decision."""

    def record_transition(self, request: PromotionRequest, transition: StateTransition) -> None:
        """Record a validated state transition."""


class Clock(Protocol):
    """Injectable clock for deterministic orchestration tests."""

    def now(self) -> datetime:
        """Return an aware UTC timestamp."""


class IdGenerator(Protocol):
    """Injectable identifier source for locally-created fault evidence."""

    def new_id(self, prefix: str) -> str:
        """Return a unique identifier beginning with a meaningful prefix."""
