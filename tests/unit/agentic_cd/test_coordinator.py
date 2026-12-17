from __future__ import annotations

from dataclasses import dataclass, field

import pytest

from agentic_harness_delivery.cd import (
    ArtifactBindingMode,
    CandidateDeployment,
    CertificationSuiteBinding,
    EnvironmentPolicy,
    EvidenceKind,
    EvidenceOutcome,
    GateEvidence,
    GatePhase,
    GateRequirement,
    ObservationEvidence,
    PromotionCoordinator,
    PromotionEvidence,
    PromotionPolicyError,
    PromotionRequest,
    PromotionState,
    RollbackPoint,
    require_candidate_artifact_binding,
    require_release_certification_binding,
)
from tests.unit.agentic_cd.conftest import (
    FixedClock,
    SequenceIds,
    make_artifacts,
    make_candidate,
    make_evidence,
    make_gate_evidence,
    make_observation,
    make_policy,
    make_release,
    make_request,
    make_rollback_point,
)


@dataclass
class Verifier:
    outcome: EvidenceOutcome = EvidenceOutcome.PASSED
    error: Exception | None = None
    kind: EvidenceKind = EvidenceKind.RELEASE_VERIFICATION
    calls: int = 0

    def verify(self, release, policy) -> PromotionEvidence:
        self.calls += 1
        if self.error:
            raise self.error
        return make_evidence(self.kind, outcome=self.outcome)


@dataclass
class Authorizer:
    outcome: EvidenceOutcome = EvidenceOutcome.PASSED
    error: Exception | None = None
    calls: int = 0

    def authorize(self, request, policy) -> PromotionEvidence:
        self.calls += 1
        if self.error:
            raise self.error
        return make_evidence(EvidenceKind.AUTHORIZATION, outcome=self.outcome)


@dataclass
class GateEvaluator:
    outcomes: dict[str, EvidenceOutcome] = field(default_factory=dict)
    errors: dict[str, Exception] = field(default_factory=dict)
    wrong_name: str | None = None
    contexts: list = field(default_factory=list)

    def evaluate(self, requirement, context) -> GateEvidence:
        self.contexts.append(context)
        if requirement.name in self.errors:
            raise self.errors[requirement.name]
        return make_gate_evidence(
            requirement,
            outcome=self.outcomes.get(requirement.name, EvidenceOutcome.PASSED),
            gate_name=self.wrong_name,
        )


@dataclass
class Deployment:
    candidate: CandidateDeployment = field(default_factory=make_candidate)
    rollback_point: RollbackPoint = field(default_factory=make_rollback_point)
    promote_outcome: EvidenceOutcome = EvidenceOutcome.PASSED
    finalize_outcome: EvidenceOutcome = EvidenceOutcome.PASSED
    rollback_outcome: EvidenceOutcome = EvidenceOutcome.PASSED
    errors: dict[str, Exception] = field(default_factory=dict)
    calls: list[str] = field(default_factory=list)
    rollback_candidates: list[CandidateDeployment | None] = field(default_factory=list)

    def _raise(self, name: str) -> None:
        if name in self.errors:
            raise self.errors[name]

    def capture_rollback_point(self, request, policy) -> RollbackPoint:
        self.calls.append("capture_rollback")
        self._raise("capture_rollback")
        return self.rollback_point

    def deploy_candidate(self, request, policy) -> CandidateDeployment:
        self.calls.append("deploy_candidate")
        self._raise("deploy_candidate")
        return self.candidate

    def promote_candidate(self, request, candidate, policy) -> PromotionEvidence:
        self.calls.append("promote_candidate")
        self._raise("promote_candidate")
        return make_evidence(EvidenceKind.PROMOTION, outcome=self.promote_outcome)

    def finalize(self, request, candidate, policy) -> PromotionEvidence:
        self.calls.append("finalize")
        self._raise("finalize")
        return make_evidence(EvidenceKind.FINALIZATION, outcome=self.finalize_outcome)

    def rollback(self, request, rollback_point, candidate, policy) -> PromotionEvidence:
        self.calls.append("rollback")
        self.rollback_candidates.append(candidate)
        self._raise("rollback")
        return make_evidence(EvidenceKind.ROLLBACK, outcome=self.rollback_outcome)


@dataclass
class Observer:
    evidence: ObservationEvidence = field(default_factory=make_observation)
    error: Exception | None = None
    calls: int = 0

    def observe(self, request, candidate, policy) -> ObservationEvidence:
        self.calls += 1
        if self.error:
            raise self.error
        return self.evidence


@dataclass
class Recorder:
    error: Exception | None = None
    evidence: list[PromotionEvidence] = field(default_factory=list)
    transitions: list = field(default_factory=list)

    def record_evidence(self, request, evidence) -> None:
        if self.error:
            raise self.error
        self.evidence.append(evidence)

    def record_transition(self, request, transition) -> None:
        if self.error:
            raise self.error
        self.transitions.append(transition)


def coordinator(
    *,
    verifier: Verifier | None = None,
    authorizer: Authorizer | None = None,
    gates: GateEvaluator | None = None,
    deployment: Deployment | None = None,
    observer: Observer | None = None,
    recorder: Recorder | None = None,
) -> tuple[PromotionCoordinator, Verifier, Authorizer, GateEvaluator, Deployment, Observer]:
    verifier = verifier or Verifier()
    authorizer = authorizer or Authorizer()
    gates = gates or GateEvaluator()
    deployment = deployment or Deployment()
    observer = observer or Observer()
    engine = PromotionCoordinator(
        verifier=verifier,
        authorizer=authorizer,
        gate_evaluator=gates,
        deployment=deployment,
        observer=observer,
        clock=FixedClock(),
        id_generator=SequenceIds(),
        recorder=recorder,
    )
    return engine, verifier, authorizer, gates, deployment, observer


def state_values(result) -> list[str]:
    return [transition.state.value for transition in result.transitions]


def test_happy_path_runs_every_control_in_governed_order() -> None:
    engine, verifier, authorizer, gates, deployment, observer = coordinator()

    result = engine.execute(make_request(), make_policy())

    assert result.succeeded
    restored = type(result).model_validate_json(result.model_dump_json())
    persisted_gate = next(item for item in restored.evidence if item.kind is EvidenceKind.GATE)
    assert isinstance(persisted_gate, GateEvidence)
    assert persisted_gate.gate_name
    assert persisted_gate.phase is GatePhase.PRE_DEPLOY
    assert result.terminal
    assert verifier.calls == 1
    assert authorizer.calls == 1
    assert [context.state for context in gates.contexts] == [
        PromotionState.AUTHORIZED,
        PromotionState.CANDIDATE_DEPLOYED,
        PromotionState.POST_DEPLOY_GATES_PASSED,
    ]
    assert deployment.calls == [
        "capture_rollback",
        "deploy_candidate",
        "promote_candidate",
        "finalize",
    ]
    assert observer.calls == 1
    assert state_values(result) == [
        "requested",
        "release_verified",
        "authorized",
        "pre_deploy_gates_passed",
        "rollback_point_captured",
        "candidate_deployed",
        "post_deploy_gates_passed",
        "pre_promotion_gates_passed",
        "candidate_promoted",
        "observing",
        "finalizing",
        "succeeded",
    ]
    assert [transition.sequence for transition in result.transitions] == list(
        range(len(result.transitions))
    )


def test_release_rejection_stops_before_authorization_or_deployment() -> None:
    engine, _, authorizer, _, deployment, _ = coordinator(
        verifier=Verifier(outcome=EvidenceOutcome.FAILED)
    )

    result = engine.execute(make_request(), make_policy())

    assert result.state == PromotionState.FAILED
    assert result.failure and result.failure.code == "release_verification_failed"
    assert authorizer.calls == 0
    assert deployment.calls == []


def test_required_certification_suite_is_verified_before_external_ports() -> None:
    request = make_request()
    policy = make_policy().model_copy(update={"require_certification_suite_binding": True})
    engine, verifier, authorizer, gates, deployment, observer = coordinator()

    with pytest.raises(
        PromotionPolicyError,
        match="requires an exact certification-suite binding",
    ):
        engine.execute(request, policy)

    assert verifier.calls == 0
    assert authorizer.calls == 0
    assert gates.contexts == []
    assert deployment.calls == []
    assert observer.calls == 0


def test_exact_certification_suite_binding_is_accepted() -> None:
    release = make_release()
    binding = CertificationSuiteBinding(
        harness_plan_digest="c" * 64,
        workload_adoption_digest="d" * 64,
        evaluation_evidence_digest="e" * 64,
        source_revision=release.source_revision,
        source_fingerprint="f" * 64,
        release_artifact_digest=release.artifact_digest,
    )

    require_release_certification_binding(
        release=release.model_copy(update={"certification_suite": binding}),
        required=True,
    )


@pytest.mark.parametrize(
    ("field", "value", "expected"),
    [
        ("source_revision", "another-revision", "source_revision"),
        (
            "release_artifact_digest",
            f"sha256:{'9' * 64}",
            "release_artifact_digest",
        ),
    ],
)
def test_certification_suite_rejects_mixed_release_evidence(
    field: str,
    value: str,
    expected: str,
) -> None:
    release = make_release()
    binding = CertificationSuiteBinding(
        harness_plan_digest="c" * 64,
        workload_adoption_digest="d" * 64,
        evaluation_evidence_digest="e" * 64,
        source_revision=release.source_revision,
        source_fingerprint="f" * 64,
        release_artifact_digest=release.artifact_digest,
    ).model_copy(update={field: value})

    with pytest.raises(PromotionPolicyError, match=expected):
        require_release_certification_binding(
            release=release.model_copy(update={"certification_suite": binding}),
            required=True,
        )


def test_verifier_exception_is_safe_and_does_not_record_raw_message() -> None:
    engine, *_ = coordinator(verifier=Verifier(error=RuntimeError("secret-token-value")))

    result = engine.execute(make_request(), make_policy())

    assert result.state == PromotionState.FAILED
    rendered = result.model_dump_json()
    assert "RuntimeError" in rendered
    assert "secret-token-value" not in rendered


def test_wrong_evidence_kind_fails_closed() -> None:
    engine, *_ = coordinator(verifier=Verifier(kind=EvidenceKind.AUTHORIZATION))

    result = engine.execute(make_request(), make_policy())

    assert result.state == PromotionState.FAILED
    assert result.evidence[0].outcome == EvidenceOutcome.ERROR


def test_authorization_denial_stops_before_gates() -> None:
    engine, _, _, gates, deployment, _ = coordinator(
        authorizer=Authorizer(outcome=EvidenceOutcome.FAILED)
    )

    result = engine.execute(make_request(), make_policy())

    assert result.state == PromotionState.FAILED
    assert gates.contexts == []
    assert deployment.calls == []


def test_required_pre_deploy_gate_failure_stops_before_mutation() -> None:
    gates = GateEvaluator(outcomes={"evaluation": EvidenceOutcome.FAILED})
    engine, _, _, _, deployment, _ = coordinator(gates=gates)

    result = engine.execute(make_request(), make_policy())

    assert result.state == PromotionState.FAILED
    assert result.failure and result.failure.code == "required_gate_failed"
    assert deployment.calls == []


def test_optional_gate_failure_is_recorded_but_does_not_block() -> None:
    policy = make_policy(
        gates=(
            GateRequirement(
                name="advisory",
                phase=GatePhase.PRE_DEPLOY,
                required=False,
            ),
        )
    )
    engine, *_ = coordinator(gates=GateEvaluator(outcomes={"advisory": EvidenceOutcome.FAILED}))

    result = engine.execute(make_request(), policy)

    assert result.succeeded
    gate = next(item for item in result.evidence if isinstance(item, GateEvidence))
    assert gate.outcome == EvidenceOutcome.FAILED


def test_mismatched_gate_evidence_fails_closed() -> None:
    engine, *_ = coordinator(gates=GateEvaluator(wrong_name="another-gate"))

    result = engine.execute(make_request(), make_policy())

    assert result.state == PromotionState.FAILED
    assert result.evidence[-1].outcome == EvidenceOutcome.ERROR


def test_rollback_capture_failure_prevents_candidate_deployment() -> None:
    deployment = Deployment(errors={"capture_rollback": RuntimeError("unavailable")})
    engine, *_ = coordinator(deployment=deployment)

    result = engine.execute(make_request(), make_policy())

    assert result.state == PromotionState.FAILED
    assert deployment.calls == ["capture_rollback"]
    assert result.failure and result.failure.code == "rollback_point_unavailable"


def test_wrong_environment_rollback_point_is_rejected() -> None:
    deployment = Deployment(rollback_point=make_rollback_point(environment="staging"))
    engine, *_ = coordinator(deployment=deployment)

    result = engine.execute(make_request(), make_policy())

    assert result.state == PromotionState.FAILED
    assert deployment.calls == ["capture_rollback"]


def test_candidate_deployment_exception_attempts_rollback_without_candidate() -> None:
    deployment = Deployment(errors={"deploy_candidate": TimeoutError("unknown completion")})
    engine, *_ = coordinator(deployment=deployment)

    result = engine.execute(make_request(), make_policy())

    assert result.state == PromotionState.ROLLED_BACK
    assert deployment.calls == ["capture_rollback", "deploy_candidate", "rollback"]
    assert deployment.rollback_candidates == [None]


@pytest.mark.parametrize("phase_gate", ["health", "approval"])
def test_required_post_mutation_gate_failure_rolls_back(phase_gate: str) -> None:
    gates = GateEvaluator(outcomes={phase_gate: EvidenceOutcome.FAILED})
    engine, *_, deployment, observer = coordinator(gates=gates)

    result = engine.execute(make_request(), make_policy())

    assert result.state == PromotionState.ROLLED_BACK
    assert deployment.calls[-1] == "rollback"
    if phase_gate == "approval":
        assert "promote_candidate" not in deployment.calls
    assert observer.calls == 0


def test_promotion_failure_rolls_back() -> None:
    deployment = Deployment(promote_outcome=EvidenceOutcome.FAILED)
    engine, *_ = coordinator(deployment=deployment)

    result = engine.execute(make_request(), make_policy())

    assert result.state == PromotionState.ROLLED_BACK
    assert deployment.calls[-2:] == ["promote_candidate", "rollback"]


@pytest.mark.parametrize(
    "observation",
    [
        make_observation(sample_count=2),
        make_observation(sample_count=3, failed_samples=1),
        make_observation(sample_count=3, duration_seconds=299),
        make_observation(outcome=EvidenceOutcome.FAILED),
    ],
)
def test_observation_policy_failure_rolls_back(observation: ObservationEvidence) -> None:
    engine, *_ = coordinator(observer=Observer(evidence=observation))

    result = engine.execute(make_request(), make_policy())

    assert result.state == PromotionState.ROLLED_BACK
    assert result.failure and result.failure.code == "observation_gate_failed"


def test_observer_exception_is_normalized_and_rolls_back() -> None:
    engine, *_ = coordinator(observer=Observer(error=ConnectionError("private endpoint")))

    result = engine.execute(make_request(), make_policy())

    assert result.state == PromotionState.ROLLED_BACK
    assert "private endpoint" not in result.model_dump_json()


def test_finalization_failure_rolls_back() -> None:
    deployment = Deployment(finalize_outcome=EvidenceOutcome.FAILED)
    engine, *_ = coordinator(deployment=deployment)

    result = engine.execute(make_request(), make_policy())

    assert result.state == PromotionState.ROLLED_BACK
    assert deployment.calls[-2:] == ["finalize", "rollback"]


def test_rollback_failure_has_distinct_terminal_state() -> None:
    deployment = Deployment(
        promote_outcome=EvidenceOutcome.FAILED,
        rollback_outcome=EvidenceOutcome.FAILED,
    )
    engine, *_ = coordinator(deployment=deployment)

    result = engine.execute(make_request(), make_policy())

    assert result.state == PromotionState.ROLLBACK_FAILED
    assert result.failure and result.failure.code == "rollback_failed"
    assert result.terminal


def test_rollback_exception_has_distinct_terminal_state() -> None:
    deployment = Deployment(
        promote_outcome=EvidenceOutcome.FAILED,
        errors={"rollback": TimeoutError("rollback uncertain")},
    )
    engine, *_ = coordinator(deployment=deployment)

    result = engine.execute(make_request(), make_policy())

    assert result.state == PromotionState.ROLLBACK_FAILED
    assert result.evidence[-1].kind == EvidenceKind.ROLLBACK
    assert result.evidence[-1].outcome == EvidenceOutcome.ERROR


def test_policy_can_explicitly_disable_rollback_for_ephemeral_environment() -> None:
    policy = make_policy(require_rollback_point=False)
    deployment = Deployment(errors={"deploy_candidate": RuntimeError("failed")})
    engine, *_ = coordinator(deployment=deployment)

    result = engine.execute(make_request(), policy)

    assert result.state == PromotionState.FAILED
    assert deployment.calls == ["deploy_candidate"]


def test_success_without_rollback_point_uses_direct_candidate_transition() -> None:
    policy = make_policy(require_rollback_point=False)
    engine, *_ = coordinator()

    result = engine.execute(make_request(), policy)

    assert result.succeeded
    assert PromotionState.ROLLBACK_POINT_CAPTURED not in [
        transition.state for transition in result.transitions
    ]


def test_post_deploy_failure_without_rollback_point_ends_failed() -> None:
    policy = make_policy(require_rollback_point=False)
    gates = GateEvaluator(outcomes={"health": EvidenceOutcome.FAILED})
    deployment = Deployment()
    engine, *_ = coordinator(gates=gates, deployment=deployment)

    result = engine.execute(make_request(), policy)

    assert result.state == PromotionState.FAILED
    assert "rollback" not in deployment.calls


@pytest.mark.parametrize(
    "candidate",
    [
        make_candidate(release_id="another-release"),
        make_candidate(environment="staging"),
    ],
)
def test_candidate_identity_mismatch_rolls_back(candidate: CandidateDeployment) -> None:
    deployment = Deployment(candidate=candidate)
    engine, *_ = coordinator(deployment=deployment)

    result = engine.execute(make_request(), make_policy())

    assert result.state == PromotionState.ROLLED_BACK
    assert deployment.calls[-1] == "rollback"


def test_exact_artifact_binding_accepts_identical_approved_deployables() -> None:
    artifacts = make_artifacts()
    request_values = make_request().model_dump()
    request_values["release"] = make_release(deployable_artifacts=artifacts)
    request = PromotionRequest.model_validate(request_values)
    policy = make_policy(artifact_binding_mode=ArtifactBindingMode.EXACT)
    engine, *_ = coordinator(
        deployment=Deployment(candidate=make_candidate(applied_artifacts=artifacts))
    )

    result = engine.execute(request, policy)

    assert result.succeeded
    assert result.candidate is not None
    assert result.candidate.applied_artifacts == artifacts


@pytest.mark.parametrize(
    "approved,applied,error",
    [
        ((), (), "requires CI-approved deployable artifacts"),
        (make_artifacts(), (), "did not report applied artifacts"),
        (
            make_artifacts(),
            (make_artifacts()[0],),
            "missing=\\['specialist'\\]",
        ),
        (
            make_artifacts(),
            make_artifacts()
            + (
                make_artifacts()[0].model_copy(
                    update={
                        "artifact_id": "unexpected",
                        "immutable_ref": "oci://registry.example/unexpected@sha256:" + "3" * 64,
                        "digest": f"sha256:{'3' * 64}",
                    }
                ),
            ),
            "extra=\\['unexpected'\\]",
        ),
        (
            make_artifacts(),
            (
                make_artifacts()[0].model_copy(update={"digest": f"sha256:{'f' * 64}"}),
                make_artifacts()[1],
            ),
            "changed=\\['supervisor'\\]",
        ),
        (
            make_artifacts(),
            (
                make_artifacts()[0].model_copy(
                    update={"immutable_ref": "oci://registry.example/substitute@sha256:" + "1" * 64}
                ),
                make_artifacts()[1],
            ),
            "changed=\\['supervisor'\\]",
        ),
        (
            make_artifacts(),
            (
                make_artifacts()[0].model_copy(update={"media_type": "application/zip"}),
                make_artifacts()[1],
            ),
            "changed=\\['supervisor'\\]",
        ),
    ],
)
def test_exact_artifact_binding_rejects_missing_extra_or_changed_deployables(
    approved,
    applied,
    error: str,
) -> None:
    with pytest.raises(PromotionPolicyError, match=error):
        require_candidate_artifact_binding(
            release=make_release(deployable_artifacts=approved),
            candidate=make_candidate(applied_artifacts=applied),
            mode=ArtifactBindingMode.EXACT,
        )


def test_exact_artifact_mismatch_fails_candidate_and_rolls_back_safely() -> None:
    approved = make_artifacts()
    request_values = make_request().model_dump()
    request_values["release"] = make_release(deployable_artifacts=approved)
    request = PromotionRequest.model_validate(request_values)
    policy = make_policy(artifact_binding_mode=ArtifactBindingMode.EXACT)
    changed = (
        approved[0].model_copy(update={"digest": f"sha256:{'f' * 64}"}),
        approved[1],
    )
    engine, *_ = coordinator(
        deployment=Deployment(candidate=make_candidate(applied_artifacts=changed))
    )

    result = engine.execute(request, policy)

    assert result.state is PromotionState.ROLLED_BACK
    assert result.failure and result.failure.code == "candidate_deployment_failed"
    assert "PromotionPolicyError" in result.model_dump_json()
    deployment_fault = next(
        evidence
        for evidence in result.evidence
        if evidence.kind is EvidenceKind.CANDIDATE_DEPLOYMENT
    )
    assert changed[0].digest not in deployment_fault.model_dump_json()


def test_release_id_artifact_binding_retains_legacy_candidate_compatibility() -> None:
    engine, *_ = coordinator()

    result = engine.execute(make_request(), make_policy())

    assert result.succeeded


def test_exact_artifact_binding_is_order_independent() -> None:
    artifacts = make_artifacts()

    require_candidate_artifact_binding(
        release=make_release(deployable_artifacts=artifacts),
        candidate=make_candidate(applied_artifacts=tuple(reversed(artifacts))),
        mode=ArtifactBindingMode.EXACT,
    )


def test_target_policy_mismatch_raises_before_external_calls() -> None:
    request = make_request()
    policy_values = make_policy().model_dump()
    policy_values["environment"] = "staging"
    policy = EnvironmentPolicy.model_validate(policy_values)
    engine, verifier, *_ = coordinator()

    with pytest.raises(PromotionPolicyError, match="does not match"):
        engine.execute(request, policy)

    assert verifier.calls == 0


def test_disallowed_source_raises_before_external_calls() -> None:
    request_values = make_request().model_dump()
    request_values["source_environment"] = "dev"
    request = PromotionRequest.model_validate(request_values)
    engine, verifier, *_ = coordinator()

    with pytest.raises(PromotionPolicyError, match="not allowed"):
        engine.execute(request, make_policy())

    assert verifier.calls == 0


def test_recorder_failure_does_not_change_authoritative_result() -> None:
    engine, *_ = coordinator(recorder=Recorder(error=RuntimeError("audit unavailable")))

    result = engine.execute(make_request(), make_policy())

    assert result.succeeded
    assert len(result.evidence) >= 9
    assert len(result.transitions) == 12


def test_recorder_receives_complete_evidence_and_transitions() -> None:
    recorder = Recorder()
    engine, *_ = coordinator(recorder=recorder)

    result = engine.execute(make_request(), make_policy())

    assert recorder.evidence == list(result.evidence)
    assert recorder.transitions == list(result.transitions)
