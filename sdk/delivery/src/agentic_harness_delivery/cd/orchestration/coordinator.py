"""Fail-closed orchestration for governed candidate promotion."""

from __future__ import annotations

from datetime import UTC, datetime
from uuid import uuid4

from agentic_harness_delivery.cd.contracts.models import (
    CandidateDeployment,
    EnvironmentPolicy,
    EvidenceKind,
    EvidenceOutcome,
    GateEvidence,
    GatePhase,
    PromotionContext,
    PromotionEvidence,
    PromotionFailure,
    PromotionRequest,
    PromotionResult,
    PromotionState,
    RollbackPoint,
    StateTransition,
    safe_exception_attributes,
)
from agentic_harness_delivery.cd.integrations.ports import (
    CandidateDeploymentPort,
    CandidateObserver,
    Clock,
    IdGenerator,
    PromotionAuthorizer,
    PromotionGateEvaluator,
    PromotionRecorder,
    ReleaseVerifier,
)
from agentic_harness_delivery.cd.policy.artifact_binding import require_candidate_artifact_binding
from agentic_harness_delivery.cd.policy.certification_binding import (
    require_release_certification_binding,
)
from agentic_harness_delivery.cd.policy.errors import (
    PromotionPolicyError,
    UncertainDeploymentEffect,
)
from agentic_harness_delivery.cd.policy.state_machine import require_transition


class SystemClock:
    """UTC system clock used outside deterministic tests."""

    def now(self) -> datetime:
        return datetime.now(UTC)


class UuidGenerator:
    """UUID identifier source used for engine-created fault evidence."""

    def new_id(self, prefix: str) -> str:
        return f"{prefix}-{uuid4()}"


class _NoOpRecorder:
    def record_evidence(self, request: PromotionRequest, evidence: PromotionEvidence) -> None:
        return None

    def record_transition(self, request: PromotionRequest, transition: StateTransition) -> None:
        return None


class PromotionCoordinator:
    """Execute a deterministic, evidence-producing promotion state machine.

    External operations are injected. Ordinary verification, authorization,
    gate, deployment, observation, and rollback faults become terminal
    :class:`PromotionResult` values rather than escaping as raw exceptions.
    Invalid requests and policies raise :class:`PromotionPolicyError` before any
    external port is called.
    """

    def __init__(
        self,
        *,
        verifier: ReleaseVerifier,
        authorizer: PromotionAuthorizer,
        gate_evaluator: PromotionGateEvaluator,
        deployment: CandidateDeploymentPort,
        observer: CandidateObserver,
        clock: Clock | None = None,
        id_generator: IdGenerator | None = None,
        recorder: PromotionRecorder | None = None,
    ) -> None:
        self._verifier = verifier
        self._authorizer = authorizer
        self._gate_evaluator = gate_evaluator
        self._deployment = deployment
        self._observer = observer
        self._clock = clock or SystemClock()
        self._ids = id_generator or UuidGenerator()
        self._recorder = recorder or _NoOpRecorder()

    def execute(
        self,
        request: PromotionRequest,
        policy: EnvironmentPolicy,
    ) -> PromotionResult:
        """Run the complete promotion and return its terminal result."""

        self._validate_request_policy(request, policy)
        run = _PromotionRun(
            request=request,
            policy=policy,
            clock=self._clock,
            ids=self._ids,
            recorder=self._recorder,
        )

        verification = run.call_evidence(
            stage="release_verification",
            kind=EvidenceKind.RELEASE_VERIFICATION,
            producer="release-verifier",
            operation=lambda: self._verifier.verify(request.release, policy),
        )
        if not run.require_pass(verification, PromotionState.RELEASE_VERIFIED):
            return run.result()

        authorization = run.call_evidence(
            stage="authorization",
            kind=EvidenceKind.AUTHORIZATION,
            producer="promotion-authorizer",
            operation=lambda: self._authorizer.authorize(request, policy),
        )
        if not run.require_pass(authorization, PromotionState.AUTHORIZED):
            return run.result()

        if not self._run_gates(run, GatePhase.PRE_DEPLOY):
            run.transition(
                PromotionState.FAILED,
                "required pre-deploy gate failed",
                run.evidence[-1],
            )
            return run.result()
        run.transition(PromotionState.PRE_DEPLOY_GATES_PASSED, "pre-deploy gates passed")

        if policy.require_rollback_point:
            try:
                run.rollback_point = self._deployment.capture_rollback_point(request, policy)
                self._validate_rollback_point(request, run.rollback_point)
                run.add_evidence(
                    run.local_evidence(
                        kind=EvidenceKind.ROLLBACK_CAPTURE,
                        outcome=EvidenceOutcome.PASSED,
                        stage="rollback_capture",
                        summary="rollback point captured",
                        producer="candidate-deployment-port",
                        artifact_ref=run.rollback_point.rollback_id,
                    )
                )
                run.transition(
                    PromotionState.ROLLBACK_POINT_CAPTURED,
                    "rollback point captured",
                    run.evidence[-1],
                )
            except Exception as error:  # noqa: BLE001 - normalized into safe evidence
                evidence = run.fault_evidence(
                    stage="rollback_capture",
                    kind=EvidenceKind.ROLLBACK_CAPTURE,
                    producer="candidate-deployment-port",
                    error=error,
                )
                run.add_evidence(evidence)
                run.fail("rollback_capture", "rollback_point_unavailable", evidence)
                return run.result()

        if not self._authorize_mutation(run, "candidate_deployment", possibly_mutated=False):
            return run.result()
        try:
            run.candidate = self._deployment.deploy_candidate(request, policy)
            self._validate_candidate(request, run.candidate, policy)
            deployment_evidence = run.local_evidence(
                kind=EvidenceKind.CANDIDATE_DEPLOYMENT,
                outcome=EvidenceOutcome.PASSED,
                stage="candidate_deployment",
                summary="candidate deployed",
                producer="candidate-deployment-port",
                artifact_ref=run.candidate.deployment_ref,
            )
            run.add_evidence(deployment_evidence)
            run.transition(
                PromotionState.CANDIDATE_DEPLOYED,
                "candidate deployed",
                deployment_evidence,
            )
        except Exception as error:  # noqa: BLE001 - deploy may have partially mutated
            evidence = run.fault_evidence(
                stage="candidate_deployment",
                kind=EvidenceKind.CANDIDATE_DEPLOYMENT,
                producer="candidate-deployment-port",
                error=error,
            )
            run.add_evidence(evidence)
            return self._rollback_or_fail(
                run,
                stage="candidate_deployment",
                code="candidate_deployment_failed",
                evidence=evidence,
            )

        if not self._run_gates(run, GatePhase.POST_DEPLOY):
            return self._rollback_or_fail_from_run(run)
        run.transition(PromotionState.POST_DEPLOY_GATES_PASSED, "post-deploy gates passed")

        if not self._run_gates(run, GatePhase.PRE_PROMOTION):
            return self._rollback_or_fail_from_run(run)
        run.transition(
            PromotionState.PRE_PROMOTION_GATES_PASSED,
            "pre-promotion gates passed",
        )

        if not self._authorize_mutation(run, "candidate_promotion", possibly_mutated=True):
            return run.result()
        promotion = run.call_evidence(
            stage="candidate_promotion",
            kind=EvidenceKind.PROMOTION,
            producer="candidate-deployment-port",
            operation=lambda: self._deployment.promote_candidate(
                request, run.require_candidate(), policy
            ),
        )
        if promotion.outcome != EvidenceOutcome.PASSED:
            run.set_failure("candidate_promotion", "candidate_promotion_failed", promotion)
            return self._rollback_or_fail_from_run(run)
        run.transition(PromotionState.CANDIDATE_PROMOTED, "candidate promoted", promotion)

        run.transition(PromotionState.OBSERVING, "observation window started")
        observation = run.call_observation(
            operation=lambda: self._observer.observe(request, run.require_candidate(), policy)
        )
        if not self._observation_passes(observation, policy):
            run.set_failure("observation", "observation_gate_failed", observation)
            return self._rollback_or_fail_from_run(run)

        run.transition(PromotionState.FINALIZING, "observation policy passed", observation)
        if not self._authorize_mutation(run, "finalization", possibly_mutated=True):
            return run.result()
        finalization = run.call_evidence(
            stage="finalization",
            kind=EvidenceKind.FINALIZATION,
            producer="candidate-deployment-port",
            operation=lambda: self._deployment.finalize(request, run.require_candidate(), policy),
        )
        if finalization.outcome != EvidenceOutcome.PASSED:
            run.set_failure("finalization", "finalization_failed", finalization)
            return self._rollback_or_fail_from_run(run)

        run.transition(PromotionState.SUCCEEDED, "promotion finalized", finalization)
        return run.result()

    @staticmethod
    def _validate_request_policy(
        request: PromotionRequest,
        policy: EnvironmentPolicy,
    ) -> None:
        if request.target_environment != policy.environment:
            raise PromotionPolicyError(
                f"request target {request.target_environment!r} does not match "
                f"policy environment {policy.environment!r}"
            )
        if request.source_environment not in policy.allowed_source_environments:
            raise PromotionPolicyError(
                f"source environment {request.source_environment!r} is not allowed"
            )
        require_release_certification_binding(
            release=request.release,
            required=policy.require_certification_suite_binding,
        )

    @staticmethod
    def _validate_candidate(
        request: PromotionRequest,
        candidate: CandidateDeployment,
        policy: EnvironmentPolicy,
    ) -> None:
        if candidate.release_id != request.release.release_id:
            raise PromotionPolicyError("candidate release does not match requested release")
        if candidate.environment != request.target_environment:
            raise PromotionPolicyError("candidate environment does not match request target")
        require_candidate_artifact_binding(
            release=request.release,
            candidate=candidate,
            mode=policy.artifact_binding_mode,
        )

    @staticmethod
    def _validate_rollback_point(
        request: PromotionRequest,
        rollback_point: RollbackPoint,
    ) -> None:
        if rollback_point.environment != request.target_environment:
            raise PromotionPolicyError("rollback point environment does not match request target")

    def _run_gates(self, run: _PromotionRun, phase: GatePhase) -> bool:
        for requirement in run.policy.gates_for(phase):
            context = run.context()
            try:
                evidence = self._gate_evaluator.evaluate(requirement, context)
                if evidence.gate_name != requirement.name or evidence.phase != phase:
                    raise PromotionPolicyError(
                        f"gate evaluator returned evidence for {evidence.phase.value}/"
                        f"{evidence.gate_name}, expected {phase.value}/{requirement.name}"
                    )
            except Exception as error:  # noqa: BLE001 - normalized into gate evidence
                evidence = GateEvidence(
                    evidence_id=run.ids.new_id("gate"),
                    outcome=EvidenceOutcome.ERROR,
                    summary=f"{requirement.name} gate raised {type(error).__name__}",
                    produced_by="promotion-gate-evaluator",
                    observed_at=run.clock.now(),
                    attributes=safe_exception_attributes(error),
                    gate_name=requirement.name,
                    phase=phase,
                )
            run.add_evidence(evidence)
            if requirement.required and evidence.outcome != EvidenceOutcome.PASSED:
                run.set_failure(
                    f"gate:{phase.value}:{requirement.name}",
                    "required_gate_failed",
                    evidence,
                )
                return False
        return True

    @staticmethod
    def _observation_passes(
        evidence: PromotionEvidence,
        policy: EnvironmentPolicy,
    ) -> bool:
        from agentic_harness_delivery.cd.contracts.models import ObservationEvidence

        if not isinstance(evidence, ObservationEvidence):
            return False
        requirements = policy.observation
        observed_seconds = (evidence.window_ended_at - evidence.window_started_at).total_seconds()
        return (
            evidence.outcome == EvidenceOutcome.PASSED
            and evidence.sample_count >= requirements.minimum_samples
            and evidence.failed_samples <= requirements.maximum_failed_samples
            and observed_seconds >= requirements.duration_seconds
        )

    def _authorize_mutation(
        self, run: _PromotionRun, stage: str, *, possibly_mutated: bool
    ) -> bool:
        """Recheck delegated authority immediately before a protected write."""

        if not run.policy.require_current_mutation_authority:
            return True
        evidence = run.call_evidence(
            stage=f"current_authority:{stage}",
            kind=EvidenceKind.AUTHORIZATION,
            producer="promotion-authorizer",
            operation=lambda: self._authorizer.authorize(run.request, run.policy),
        )
        if evidence.outcome is EvidenceOutcome.PASSED:
            return True
        run.set_failure(stage, "current_mutation_authority_denied", evidence)
        run.transition(
            PromotionState.RECONCILIATION_REQUIRED if possibly_mutated else PromotionState.FAILED,
            "current authority denied; no new provider write",
            evidence,
        )
        return False

    def _rollback_or_fail_from_run(self, run: _PromotionRun) -> PromotionResult:
        failure = run.failure
        if failure is None:
            raise RuntimeError("rollback requested without a recorded failure")
        evidence = next(
            (item for item in reversed(run.evidence) if item.evidence_id == failure.evidence_id),
            run.evidence[-1],
        )
        return self._rollback_or_fail(
            run,
            stage=failure.stage,
            code=failure.code,
            evidence=evidence,
        )

    def _rollback_or_fail(
        self,
        run: _PromotionRun,
        *,
        stage: str,
        code: str,
        evidence: PromotionEvidence,
    ) -> PromotionResult:
        run.set_failure(stage, code, evidence)
        if evidence.outcome is EvidenceOutcome.UNCERTAIN:
            run.transition(
                PromotionState.RECONCILIATION_REQUIRED,
                "provider effect unconfirmed; automatic compensation withheld",
                evidence,
            )
            return run.result()
        if run.rollback_point is None:
            run.transition(
                PromotionState.FAILED, "promotion failed without rollback point", evidence
            )
            return run.result()

        if not self._authorize_mutation(run, "rollback", possibly_mutated=True):
            return run.result()
        run.transition(PromotionState.ROLLING_BACK, "promotion failed; rollback started", evidence)
        rollback = run.call_evidence(
            stage="rollback",
            kind=EvidenceKind.ROLLBACK,
            producer="candidate-deployment-port",
            operation=lambda: self._deployment.rollback(
                run.request,
                run.require_rollback_point(),
                run.candidate,
                run.policy,
            ),
        )
        if rollback.outcome is EvidenceOutcome.UNCERTAIN:
            run.set_failure("rollback", "rollback_outcome_uncertain", rollback)
            run.transition(
                PromotionState.RECONCILIATION_REQUIRED,
                "rollback effect unconfirmed; independent reconciliation required",
                rollback,
            )
        elif rollback.outcome == EvidenceOutcome.PASSED:
            run.transition(PromotionState.ROLLED_BACK, "rollback completed", rollback)
        else:
            run.failure = PromotionFailure(
                stage="rollback",
                code="rollback_failed",
                message="rollback did not complete successfully",
                evidence_id=rollback.evidence_id,
            )
            run.transition(PromotionState.ROLLBACK_FAILED, "rollback failed", rollback)
        return run.result()


class _PromotionRun:
    """Mutable execution accumulator hidden behind immutable public results."""

    def __init__(
        self,
        *,
        request: PromotionRequest,
        policy: EnvironmentPolicy,
        clock: Clock,
        ids: IdGenerator,
        recorder: PromotionRecorder,
    ) -> None:
        self.request = request
        self.policy = policy
        self.clock = clock
        self.ids = ids
        self.recorder = recorder
        self.state = PromotionState.REQUESTED
        self.candidate: CandidateDeployment | None = None
        self.rollback_point: RollbackPoint | None = None
        self.evidence: list[PromotionEvidence] = []
        self.transitions: list[StateTransition] = []
        self.failure: PromotionFailure | None = None
        self._append_transition(None, PromotionState.REQUESTED, "promotion requested", ())

    def context(self) -> PromotionContext:
        return PromotionContext(
            request=self.request,
            policy=self.policy,
            state=self.state,
            candidate=self.candidate,
            rollback_point=self.rollback_point,
            evidence=tuple(self.evidence),
        )

    def result(self) -> PromotionResult:
        return PromotionResult(
            request=self.request,
            policy_ref=self.policy.ref,
            state=self.state,
            candidate=self.candidate,
            rollback_point=self.rollback_point,
            evidence=tuple(self.evidence),
            transitions=tuple(self.transitions),
            failure=self.failure,
        )

    def add_evidence(self, evidence: PromotionEvidence) -> None:
        self.evidence.append(evidence)
        try:
            self.recorder.record_evidence(self.request, evidence)
        except Exception:  # noqa: BLE001 - recorder is a non-authoritative mirror
            pass

    def call_evidence(
        self,
        *,
        stage: str,
        kind: EvidenceKind,
        producer: str,
        operation,
    ) -> PromotionEvidence:
        try:
            evidence = operation()
            if evidence.kind != kind:
                raise PromotionPolicyError(
                    f"{stage} returned {evidence.kind.value} evidence; expected {kind.value}"
                )
        except Exception as error:  # noqa: BLE001 - normalized into safe evidence
            evidence = self.fault_evidence(
                stage=stage,
                kind=kind,
                producer=producer,
                error=error,
            )
        self.add_evidence(evidence)
        return evidence

    def call_observation(self, *, operation) -> PromotionEvidence:
        from agentic_harness_delivery.cd.contracts.models import ObservationEvidence

        try:
            evidence = operation()
            if not isinstance(evidence, ObservationEvidence):
                raise PromotionPolicyError("observer returned non-observation evidence")
        except Exception as error:  # noqa: BLE001 - normalized into safe evidence
            evidence = self.fault_evidence(
                stage="observation",
                kind=EvidenceKind.OBSERVATION,
                producer="candidate-observer",
                error=error,
            )
        self.add_evidence(evidence)
        return evidence

    def local_evidence(
        self,
        *,
        kind: EvidenceKind,
        outcome: EvidenceOutcome,
        stage: str,
        summary: str,
        producer: str,
        artifact_ref: str | None = None,
    ) -> PromotionEvidence:
        return PromotionEvidence(
            evidence_id=self.ids.new_id(stage),
            kind=kind,
            outcome=outcome,
            summary=summary,
            produced_by=producer,
            observed_at=self.clock.now(),
            artifact_ref=artifact_ref,
        )

    def fault_evidence(
        self,
        *,
        stage: str,
        kind: EvidenceKind,
        producer: str,
        error: Exception,
    ) -> PromotionEvidence:
        return PromotionEvidence(
            evidence_id=self.ids.new_id(stage),
            kind=kind,
            outcome=(
                EvidenceOutcome.UNCERTAIN
                if isinstance(error, UncertainDeploymentEffect)
                else EvidenceOutcome.ERROR
            ),
            summary=f"{stage} raised {type(error).__name__}",
            produced_by=producer,
            observed_at=self.clock.now(),
            attributes=safe_exception_attributes(error),
        )

    def require_pass(
        self,
        evidence: PromotionEvidence,
        target: PromotionState,
    ) -> bool:
        if evidence.outcome == EvidenceOutcome.PASSED:
            self.transition(target, f"{evidence.kind.value} passed", evidence)
            return True
        self.set_failure(
            evidence.kind.value,
            f"{evidence.kind.value}_failed",
            evidence,
        )
        self.transition(PromotionState.FAILED, f"{evidence.kind.value} failed", evidence)
        return False

    def set_failure(
        self,
        stage: str,
        code: str,
        evidence: PromotionEvidence,
    ) -> None:
        self.failure = PromotionFailure(
            stage=stage,
            code=code,
            message=evidence.summary,
            evidence_id=evidence.evidence_id,
        )

    def fail(
        self,
        stage: str,
        code: str,
        evidence: PromotionEvidence,
    ) -> None:
        self.set_failure(stage, code, evidence)
        self.transition(PromotionState.FAILED, f"{stage} failed", evidence)

    def transition(
        self,
        target: PromotionState,
        reason: str,
        *evidence: PromotionEvidence,
    ) -> None:
        require_transition(self.state, target)
        previous = self.state
        self.state = target
        self._append_transition(
            previous,
            target,
            reason,
            tuple(item.evidence_id for item in evidence),
        )

    def _append_transition(
        self,
        previous: PromotionState | None,
        state: PromotionState,
        reason: str,
        evidence_ids: tuple[str, ...],
    ) -> None:
        transition = StateTransition(
            sequence=len(self.transitions),
            previous_state=previous,
            state=state,
            reason=reason,
            occurred_at=self.clock.now(),
            evidence_ids=evidence_ids,
        )
        self.transitions.append(transition)
        try:
            self.recorder.record_transition(self.request, transition)
        except Exception:  # noqa: BLE001 - result retains the authoritative history
            pass

    def require_candidate(self) -> CandidateDeployment:
        if self.candidate is None:
            raise RuntimeError("candidate is not available")
        return self.candidate

    def require_rollback_point(self) -> RollbackPoint:
        if self.rollback_point is None:
            raise RuntimeError("rollback point is not available")
        return self.rollback_point
