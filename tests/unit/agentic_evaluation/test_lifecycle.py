"""Evaluation-owned lifecycle inventory and cleanup tests."""

import pytest

from agentic_harness.governance.evaluation.lifecycle import (
    EvaluationResourceKind,
    EvaluationResourceRef,
    EvaluationTeardownPlan,
    execute_evaluation_teardown,
)

_ACCOUNT = "123456789012"
_REGION = "us-west-2"
_OWNERSHIP = {
    "project": "example-agent",
    "environment": "test",
    "managed-by": "agentic-evaluation",
}


def _arn(kind: str, resource_id: str) -> str:
    return f"arn:aws:bedrock-agentcore:{_REGION}:{_ACCOUNT}:{kind}/{resource_id}"


def test_teardown_orders_consumers_before_producers():
    resources = (
        EvaluationResourceRef(
            kind=EvaluationResourceKind.DATASET,
            resource_id="consumer-dataset-1",
            resource_arn=_arn("dataset", "consumer-dataset-1"),
            resource_tags=_OWNERSHIP,
            dataset_version="1",
        ),
        EvaluationResourceRef(
            kind=EvaluationResourceKind.CONFIGURATION_BUNDLE,
            resource_id="consumer-bundle-1",
            resource_arn=_arn("configuration-bundle", "consumer-bundle-1"),
            resource_tags=_OWNERSHIP,
        ),
        EvaluationResourceRef(
            kind=EvaluationResourceKind.AB_TEST,
            resource_id="consumer-ab-1",
            resource_arn=_arn("ab-test", "consumer-ab-1"),
            resource_tags=_OWNERSHIP,
        ),
        EvaluationResourceRef(
            kind=EvaluationResourceKind.ONLINE_CONFIG,
            resource_id="consumer-online-1",
            resource_arn=_arn("online-evaluation-config", "consumer-online-1"),
            resource_tags=_OWNERSHIP,
        ),
    )
    deleted = []

    class Lifecycle:
        def delete_and_wait(self, resource):
            deleted.append(resource)

    ordered = execute_evaluation_teardown(
        EvaluationTeardownPlan(
            resources=resources,
            account_id=_ACCOUNT,
            region=_REGION,
            environment="test",
            ownership_tags=_OWNERSHIP,
        ),
        lifecycle=Lifecycle(),
    )
    assert [item.kind for item in ordered] == [
        EvaluationResourceKind.AB_TEST,
        EvaluationResourceKind.ONLINE_CONFIG,
        EvaluationResourceKind.CONFIGURATION_BUNDLE,
        EvaluationResourceKind.DATASET,
    ]
    assert deleted == list(ordered)


def test_lifecycle_inventory_is_deeply_immutable():
    plan = EvaluationTeardownPlan(
        resources=(
            EvaluationResourceRef(
                kind=EvaluationResourceKind.BATCH_EVALUATION,
                resource_id="consumer-batch-1",
                resource_arn=_arn("batch-evaluate", "consumer-batch-1"),
                resource_tags=_OWNERSHIP,
            ),
        ),
        account_id=_ACCOUNT,
        region=_REGION,
        environment="test",
        ownership_tags=_OWNERSHIP,
    )
    assert isinstance(plan.resources, tuple)


def test_lifecycle_inventory_rejects_cross_account_or_unowned_resources():
    with pytest.raises(ValueError, match="account and region"):
        EvaluationTeardownPlan(
            resources=(
                EvaluationResourceRef(
                    kind=EvaluationResourceKind.EVALUATOR,
                    resource_id="consumer-evaluator-1",
                    resource_arn=(
                        "arn:aws:bedrock-agentcore:us-west-2:999999999999:"
                        "evaluator/consumer-evaluator-1"
                    ),
                    resource_tags=_OWNERSHIP,
                ),
            ),
            account_id=_ACCOUNT,
            region=_REGION,
            environment="test",
            ownership_tags=_OWNERSHIP,
        )


@pytest.mark.parametrize(
    "output_uri",
    (
        "s3://other-bucket/evaluation/results/job-1/",
        "s3://evaluation-bucket/other-prefix/job-1/",
    ),
)
def test_lifecycle_inventory_rejects_bedrock_output_outside_approved_root(
    output_uri,
):
    with pytest.raises(ValueError, match="approved S3 root"):
        EvaluationTeardownPlan(
            resources=(
                EvaluationResourceRef(
                    kind=EvaluationResourceKind.BEDROCK_EVALUATION_JOB,
                    resource_id="a1b2c3d4e5f6",
                    resource_arn=(
                        "arn:aws:bedrock:us-west-2:123456789012:evaluation-job/a1b2c3d4e5f6"
                    ),
                    resource_tags=_OWNERSHIP,
                    output_s3_uri=output_uri,
                ),
            ),
            account_id=_ACCOUNT,
            region=_REGION,
            environment="test",
            ownership_tags=_OWNERSHIP,
            output_s3_uri_prefix="s3://evaluation-bucket/evaluation/results/",
        )

    with pytest.raises(ValueError, match="resource tags"):
        EvaluationTeardownPlan(
            resources=(
                EvaluationResourceRef(
                    kind=EvaluationResourceKind.EVALUATOR,
                    resource_id="unowned-evaluator-1",
                    resource_arn=_arn("evaluator", "unowned-evaluator-1"),
                    resource_tags={
                        **_OWNERSHIP,
                        "environment": "staging",
                    },
                ),
            ),
            account_id=_ACCOUNT,
            region=_REGION,
            environment="test",
            ownership_tags=_OWNERSHIP,
        )
