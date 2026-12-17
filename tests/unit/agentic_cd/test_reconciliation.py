"""Safety probes for uncertain dispatch and authority revoked during promotion."""

from dataclasses import dataclass

import pytest

from agentic_harness_delivery.cd import (
    EvidenceKind,
    EvidenceOutcome,
    PromotionResult,
    PromotionState,
    UncertainDeploymentEffect,
)
from tests.unit.agentic_cd.conftest import make_evidence, make_policy, make_request
from tests.unit.agentic_cd.test_coordinator import (
    Authorizer,
    Deployment,
    GateEvaluator,
    coordinator,
)


@pytest.mark.parametrize(
    ("stage", "expected_calls"),
    [
        ("deploy_candidate", ["capture_rollback", "deploy_candidate"]),
        ("promote_candidate", ["capture_rollback", "deploy_candidate", "promote_candidate"]),
        (
            "finalize",
            ["capture_rollback", "deploy_candidate", "promote_candidate", "finalize"],
        ),
    ],
)
def test_uncertain_write_never_triggers_blind_compensation(stage, expected_calls):
    deployment = Deployment(errors={stage: UncertainDeploymentEffect()})
    engine, *_ = coordinator(deployment=deployment)
    result = engine.execute(make_request(), make_policy())

    assert result.state is PromotionState.RECONCILIATION_REQUIRED
    assert result.requires_reconciliation and result.terminal and not result.succeeded
    assert deployment.calls == expected_calls
    assert result.evidence[-1].outcome is EvidenceOutcome.UNCERTAIN
    assert PromotionResult.model_validate_json(result.model_dump_json()).requires_reconciliation


def test_uncertain_rollback_preserves_unconfirmed_outcome():
    deployment = Deployment(errors={"rollback": UncertainDeploymentEffect()})
    gates = GateEvaluator(outcomes={"post-deploy-health": EvidenceOutcome.FAILED})
    # Use the actual configured post-deployment gate, rather than a made-up name.
    policy = make_policy()
    post_gate = next(g.name for g in policy.gates if g.phase.value == "post_deploy")
    gates.outcomes = {post_gate: EvidenceOutcome.FAILED}
    engine, *_ = coordinator(deployment=deployment, gates=gates)
    result = engine.execute(make_request(), policy)

    assert result.requires_reconciliation
    assert result.failure and result.failure.code == "rollback_outcome_uncertain"
    assert deployment.calls.count("rollback") == 1
    assert "promote_candidate" not in deployment.calls


@dataclass
class RevokingAuthorizer(Authorizer):
    deny_at: int = 2

    def authorize(self, request, policy):
        self.calls += 1
        return make_evidence(
            EvidenceKind.AUTHORIZATION,
            outcome=EvidenceOutcome.FAILED if self.calls >= self.deny_at else EvidenceOutcome.PASSED,
        )


@pytest.mark.parametrize(
    ("deny_at", "state", "expected_calls"),
    [
        (2, PromotionState.FAILED, ["capture_rollback"]),
        (3, PromotionState.RECONCILIATION_REQUIRED, ["capture_rollback", "deploy_candidate"]),
        (
            4,
            PromotionState.RECONCILIATION_REQUIRED,
            ["capture_rollback", "deploy_candidate", "promote_candidate"],
        ),
    ],
)
def test_current_authority_rechecked_before_each_write(deny_at, state, expected_calls):
    authorizer = RevokingAuthorizer(deny_at=deny_at)
    engine, _, _, _, deployment, _ = coordinator(authorizer=authorizer)
    policy = make_policy().model_copy(update={"require_current_mutation_authority": True})
    result = engine.execute(make_request(), policy)

    assert result.state is state
    assert result.failure and result.failure.code == "current_mutation_authority_denied"
    assert deployment.calls == expected_calls
    assert "rollback" not in deployment.calls


def test_revoked_compensation_authority_does_not_restore():
    policy = make_policy().model_copy(update={"require_current_mutation_authority": True})
    post_gate = next(g.name for g in policy.gates if g.phase.value == "post_deploy")
    engine, _, _, _, deployment, _ = coordinator(
        authorizer=RevokingAuthorizer(deny_at=3),
        gates=GateEvaluator(outcomes={post_gate: EvidenceOutcome.FAILED}),
    )
    result = engine.execute(make_request(), policy)

    assert result.requires_reconciliation
    assert deployment.calls == ["capture_rollback", "deploy_candidate"]


def test_current_authority_mode_preserves_full_success_order():
    authorizer = Authorizer()
    engine, *_ = coordinator(authorizer=authorizer)
    result = engine.execute(
        make_request(),
        make_policy().model_copy(update={"require_current_mutation_authority": True}),
    )
    assert result.succeeded
    assert authorizer.calls == 4  # Initial decision, deploy, promote, finalize.
