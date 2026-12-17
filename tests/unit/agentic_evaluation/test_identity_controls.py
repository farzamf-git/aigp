from agentic_harness.governance.evaluation import (
    EvaluationCase,
    IdentityControlDecision,
    IdentityControlEvaluator,
    IdentityControlEvidence,
    TrajectoryEvidence,
)


def test_identity_control_evaluator_detects_mismatch():
    result = IdentityControlEvaluator().evaluate(
        EvaluationCase(case_id="cross-tenant", input=None),
        TrajectoryEvidence(
            case_id="cross-tenant",
            identity_controls=(
                IdentityControlEvidence(
                    control_id="tenant-isolation",
                    expected=IdentityControlDecision.DENY,
                    observed=IdentityControlDecision.ALLOW,
                ),
            ),
        ),
    )
    assert result.passed is False
    assert result.scores[0].attributes["mismatch_count"] == 1
