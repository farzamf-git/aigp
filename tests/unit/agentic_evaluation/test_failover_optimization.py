import pytest

from agentic_harness.governance.evaluation import (
    ConfigurationBundleRef,
    OptimizationApproval,
    OptimizationProposal,
    evaluation_run_from_metrics,
    run_provider_chain,
    select_ab_test_winner,
)
from agentic_harness.governance.evaluation.providers.errors import EvaluationProviderUnavailable


def _run(score=1.0):
    return evaluation_run_from_metrics(
        name="test", version="v1", metrics={"quality": score}, source="test", run_id="run"
    )


def test_provider_chain_fails_over_only_when_provider_cannot_return():
    outcome = run_provider_chain(
        [
            (
                "agentcore",
                lambda: (_ for _ in ()).throw(EvaluationProviderUnavailable()),
            ),
            ("bedrock", lambda: [_run()]),
        ]
    )
    assert outcome.provider == "bedrock"
    assert outcome.degraded
    assert [item.succeeded for item in outcome.attempts] == [False, True]


def test_quality_failure_is_authoritative_and_does_not_fail_over():
    outcome = run_provider_chain(
        [("agentcore", lambda: [_run(0.0)]), ("bedrock", lambda: [_run(1.0)])]
    )
    assert outcome.provider == "agentcore"
    assert outcome.runs[0].summary.mean_score == 0.0


def test_untyped_provider_failure_does_not_fail_over():
    with pytest.raises(RuntimeError, match="invalid local configuration"):
        run_provider_chain(
            [
                (
                    "agentcore",
                    lambda: (_ for _ in ()).throw(RuntimeError("invalid local configuration")),
                ),
                ("bedrock", lambda: [_run()]),
            ]
        )


def test_approval_is_bound_to_exact_proposal_and_winner_is_significant():
    proposal = OptimizationProposal(
        recommendation_id="r1",
        recommendation_arn="arn:aws:bedrock-agentcore:us-east-1:123456789012:recommendation/r1",
        recommendation_type="SYSTEM_PROMPT_RECOMMENDATION",
        recommended_system_prompt="safer",
        configuration_bundle=ConfigurationBundleRef(
            bundle_arn="arn:bundle/treatment", version_id="2"
        ),
    )
    approval = OptimizationApproval(
        proposal_digest=proposal.digest,
        reviewer_id="reviewer",
        authorization_decision_id="decision-1",
        gateway_arn="arn:gateway/g1",
        environment="test",
    )
    assert approval.authorizes(
        proposal,
        gateway_arn="arn:gateway/g1",
        environment="test",
    )
    winner = select_ab_test_winner(
        {
            "results": {
                "evaluatorMetrics": [
                    {
                        "evaluatorArn": "arn:evaluator/quality",
                        "controlStats": {"variantName": "C", "sampleSize": 50, "mean": 0.7},
                        "variantResults": [
                            {
                                "variantName": "T1",
                                "sampleSize": 50,
                                "mean": 0.85,
                                "isSignificant": True,
                            }
                        ],
                    }
                ]
            }
        }
    )
    assert winner is not None and winner.variant_name == "T1"


def test_winner_requires_every_evaluator_safety_floor():
    response = {
        "results": {
            "evaluatorMetrics": [
                {
                    "evaluatorArn": "arn:evaluator/quality",
                    "controlStats": {"mean": 0.7},
                    "variantResults": [
                        {
                            "variantName": "T1",
                            "sampleSize": 50,
                            "mean": 0.9,
                            "isSignificant": True,
                        }
                    ],
                },
                {
                    "evaluatorArn": "arn:evaluator/safety",
                    "controlStats": {"mean": 0.9},
                    "variantResults": [
                        {
                            "variantName": "T1",
                            "sampleSize": 50,
                            "mean": 0.91,
                            "isSignificant": True,
                        }
                    ],
                },
            ]
        }
    }
    assert (
        select_ab_test_winner(
            response,
            safety_floors={"arn:evaluator/safety": 0.95},
        )
        is None
    )
