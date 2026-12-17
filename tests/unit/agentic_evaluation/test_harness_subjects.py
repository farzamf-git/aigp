"""Exact AgentCore Harness subject and evidence-binding tests."""

from datetime import UTC, datetime

import pytest

from agentic_harness.governance.evaluation import EvaluationSubjectKind, EvaluationSubjectRef
from agentic_harness.governance.evaluation.providers.agentcore import (
    AgentCoreBatchEvaluationSpec,
    run_agentcore_batch_evaluation,
    verify_agentcore_harness_subject,
)
from agentic_harness.governance.evaluation.providers.errors import EvaluationProviderResultInvalid
from agentic_harness.shared.contracts import SafeReference

HARNESS_ID = "ExampleHarness-ABCDEFGHIJ"
HARNESS_ARN = f"arn:aws:bedrock-agentcore:us-west-2:123456789012:harness/{HARNESS_ID}"
ENDPOINT_NAME = "production"
ENDPOINT_ARN = f"{HARNESS_ARN}/harness-endpoint/{ENDPOINT_NAME}"


def _subject() -> EvaluationSubjectRef:
    return EvaluationSubjectRef(
        kind=EvaluationSubjectKind.AGENTCORE_HARNESS,
        resource_arn=HARNESS_ARN,
        version="7",
        endpoint_arn=ENDPOINT_ARN,
        endpoint_name=ENDPOINT_NAME,
        evidence_ref=SafeReference(
            value="ref_harness",
            kind="managed-resource",
            purpose="evaluation-subject",
            algorithm="hmac-sha256",
            key_version="v1",
            purpose_version="v1",
            environment="test",
            security_domain="consumer",
        ),
    )


class _Adapter:
    def get_harness(self, request):
        return {
            "harness": {
                "harnessId": request["harnessId"],
                "harnessName": "ExampleHarness",
                "arn": HARNESS_ARN,
                "status": "READY",
            }
        }

    def get_harness_endpoint(self, request):
        return {
            "endpoint": {
                "harnessId": request["harnessId"],
                "endpointName": request["endpointName"],
                "arn": ENDPOINT_ARN,
                "status": "READY",
                "liveVersion": "7",
                "targetVersion": "7",
            }
        }


def test_harness_subject_requires_endpoint_belonging_to_harness():
    with pytest.raises(ValueError, match="does not belong"):
        EvaluationSubjectRef(
            kind=EvaluationSubjectKind.AGENTCORE_HARNESS,
            resource_arn=HARNESS_ARN,
            version="7",
            endpoint_arn=(
                "arn:aws:bedrock-agentcore:us-west-2:123456789012:"
                "harness/OtherHarness-ABCDEFGHIJ/harness-endpoint/production"
            ),
            endpoint_name=ENDPOINT_NAME,
            evidence_ref=_subject().evidence_ref,
        )


def test_harness_subject_verifies_exact_live_and_target_version():
    assert (
        verify_agentcore_harness_subject(_subject(), adapter=_Adapter())
        == "ExampleHarness.production"
    )


def test_harness_subject_rejects_endpoint_rollout_in_progress():
    class Mismatch(_Adapter):
        def get_harness_endpoint(self, request):
            response = super().get_harness_endpoint(request)
            response["endpoint"]["liveVersion"] = "6"
            return response

    with pytest.raises(EvaluationProviderResultInvalid, match="exact version"):
        verify_agentcore_harness_subject(_subject(), adapter=Mismatch())


def test_harness_batch_requires_run_scoped_subject_bound_sessions():
    class Adapter(_Adapter):
        def start_batch_evaluation(self, _request):
            return {
                "batchEvaluationId": "batch-1",
                "batchEvaluationArn": (
                    "arn:aws:bedrock-agentcore:us-west-2:123456789012:batch-evaluate/batch-1"
                ),
                "batchEvaluationName": _request["batchEvaluationName"],
                "status": "PENDING",
                "createdAt": datetime(2026, 9, 22, tzinfo=UTC),
            }

        def get_batch_evaluation(self, _request):
            return {
                "batchEvaluationId": _request["batchEvaluationId"],
                "batchEvaluationArn": (
                    "arn:aws:bedrock-agentcore:us-west-2:123456789012:"
                    f"batch-evaluate/{_request['batchEvaluationId']}"
                ),
                "batchEvaluationName": "harness-batch",
                "createdAt": datetime(2026, 9, 22, tzinfo=UTC),
                "status": "COMPLETED",
                "evaluationResults": {
                    "numberOfSessionsCompleted": 1,
                    "numberOfSessionsInProgress": 0,
                    "numberOfSessionsFailed": 0,
                    "numberOfSessionsIgnored": 0,
                    "totalNumberOfSessions": 1,
                    "evaluatorSummaries": [
                        {
                            "evaluatorId": "quality",
                            "statistics": {"averageScore": 0.9},
                            "totalEvaluated": 1,
                            "totalFailed": 0,
                        }
                    ],
                },
            }

    def run_job(**kwargs):
        identifier = kwargs["launch"]()
        return kwargs["poll"](identifier)

    base = dict(
        name="harness_batch",
        log_group_names=("logs",),
        service_names=("ExampleHarness.production",),
        evaluator_ids=("quality",),
        subject=_subject(),
        session_binding_prefix="eval-ref_harness-",
    )
    with pytest.raises(EvaluationProviderResultInvalid, match="provenance"):
        run_agentcore_batch_evaluation(
            AgentCoreBatchEvaluationSpec(**base, session_ids=("old-session",)),
            adapter=Adapter(),
            run_job=run_job,
        )

    result = run_agentcore_batch_evaluation(
        AgentCoreBatchEvaluationSpec(
            **base,
            session_ids=("eval-ref_harness-session-1",),
        ),
        adapter=Adapter(),
        run_job=run_job,
    )
    assert result.attributes["evaluation_session_provenance_verified"] is True
