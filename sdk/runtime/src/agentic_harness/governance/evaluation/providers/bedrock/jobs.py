"""Generic Bedrock model-evaluation job execution."""

from __future__ import annotations

from collections.abc import Callable
from typing import Any

from pydantic import Field

from agentic_harness.governance.evaluation.contracts.immutability import (
    DeepImmutableSchema as ImmutableSchema,
)
from agentic_harness.governance.evaluation.contracts.models import (
    EvaluationRun,
    EvaluationSubjectKind,
    EvaluationSubjectRef,
    RegressionBudget,
)
from agentic_harness.governance.evaluation.execution.jobs import JobRunner
from agentic_harness.governance.evaluation.providers.errors import EvaluationProviderResultInvalid
from agentic_harness.governance.evaluation.providers.names import managed_name
from agentic_harness.governance.evaluation.providers.normalization import (
    evaluation_run_from_bedrock_job,
)

ScoreFetcher = Callable[[dict[str, Any], "BedrockEvaluationJobSpec"], dict[str, Any]]


class BedrockEvaluationJobSpec(ImmutableSchema):
    """Host-supplied dataset, model, metrics, and gate for a Bedrock job."""

    name: str = Field(min_length=1, max_length=128)
    dataset_name: str = Field(min_length=1, max_length=128)
    dataset_s3_uri: str
    output_s3_uri: str
    role_arn: str
    customer_encryption_key_id: str | None = None
    target_model_id: str
    evaluator_model_id: str
    metric_names: tuple[str, ...]
    thresholds: dict[str, float] = Field(default_factory=dict)
    budget: RegressionBudget | None = None
    max_attempts: int = Field(default=60, ge=1)
    poll_interval_seconds: float = Field(default=10.0, gt=0)
    source_revision: str = Field(min_length=1, max_length=128)
    job_tags: dict[str, str] = Field(default_factory=dict)
    subject: EvaluationSubjectRef | None = None


def run_bedrock_evaluation_job(
    spec: BedrockEvaluationJobSpec,
    *,
    adapter: Any,
    fetch_scores: ScoreFetcher,
    run_job: JobRunner,
    sleep: Callable[[float], None] | None = None,
) -> EvaluationRun:
    """Launch, poll, fetch, normalize, and gate one Bedrock evaluation job."""

    if spec.subject is not None and spec.subject.kind is EvaluationSubjectKind.AGENTCORE_HARNESS:
        raise EvaluationProviderResultInvalid(
            "Bedrock model evaluation cannot certify an AgentCore Harness subject"
        )
    job_name = managed_name(spec.name)

    def launch() -> str:
        output_uri = f"{spec.output_s3_uri.rstrip('/')}/{job_name}/{spec.source_revision}/"
        response = adapter.create_evaluation_job(
            {
                "jobName": job_name,
                "roleArn": spec.role_arn,
                **(
                    {"customerEncryptionKeyId": spec.customer_encryption_key_id}
                    if spec.customer_encryption_key_id
                    else {}
                ),
                "evaluationConfig": {
                    "automated": {
                        "datasetMetricConfigs": [
                            {
                                "taskType": "General",
                                "dataset": {
                                    "name": spec.dataset_name,
                                    "datasetLocation": {"s3Uri": spec.dataset_s3_uri},
                                },
                                "metricNames": list(spec.metric_names),
                            }
                        ],
                        "evaluatorModelConfig": {
                            "bedrockEvaluatorModels": [{"modelIdentifier": spec.evaluator_model_id}]
                        },
                    }
                },
                "inferenceConfig": {
                    "models": [{"bedrockModel": {"modelIdentifier": spec.target_model_id}}]
                },
                "outputDataConfig": {"s3Uri": output_uri},
                "jobTags": [
                    {"key": key, "value": value} for key, value in sorted(spec.job_tags.items())
                ],
            }
        )
        identifier = response.get("jobArn")
        if not identifier:
            raise RuntimeError("Bedrock did not return jobArn")
        return str(identifier)

    kwargs: dict[str, Any] = {
        "launch": launch,
        "poll": lambda identifier: adapter.get_evaluation_job({"jobIdentifier": identifier}),
        "status_of": lambda response: str(response.get("status", "")),
        "max_attempts": spec.max_attempts,
        "poll_interval_s": spec.poll_interval_seconds,
    }
    if sleep is not None:
        kwargs["sleep"] = sleep
    terminal = run_job(**kwargs)
    _require_bound_bedrock_job(terminal, spec=spec, job_name=job_name)
    return evaluation_run_from_bedrock_job(
        fetch_scores(terminal, spec),
        job_name=job_name,
        thresholds=spec.thresholds,
        budget=spec.budget,
        attributes={
            "source_revision": spec.source_revision,
            "provider_binding_verified": True,
            **(
                {
                    "evaluation_subject_kind": spec.subject.kind.value,
                    "evaluation_subject_version": spec.subject.version,
                    "evaluation_subject_ref": spec.subject.evidence_ref.value,
                    "evaluation_subject_endpoint_pinned": (spec.subject.endpoint_arn is not None),
                    "evaluation_subject_binding_verified": True,
                }
                if spec.subject is not None
                else {}
            ),
        },
    )


def _require_bound_bedrock_job(
    terminal: dict[str, Any],
    *,
    spec: BedrockEvaluationJobSpec,
    job_name: str,
) -> None:
    """Bind terminal evidence to the exact job, dataset, revision, and models."""

    if str(terminal.get("status", "")).upper() != "COMPLETED":
        raise EvaluationProviderResultInvalid("Bedrock evaluation job was not completed")
    if terminal.get("jobName") != job_name or not terminal.get("jobArn"):
        raise EvaluationProviderResultInvalid("Bedrock result was not bound to the launched job")
    if spec.customer_encryption_key_id and (
        terminal.get("customerEncryptionKeyId") != spec.customer_encryption_key_id
    ):
        raise EvaluationProviderResultInvalid(
            "Bedrock evaluation job did not use the requested customer KMS key"
        )
    expected_output = f"{spec.output_s3_uri.rstrip('/')}/{job_name}/{spec.source_revision}/"
    if (terminal.get("outputDataConfig") or {}).get("s3Uri") != expected_output:
        raise EvaluationProviderResultInvalid("Bedrock output prefix did not match the job")
    automated = (terminal.get("evaluationConfig") or {}).get("automated") or {}
    datasets = automated.get("datasetMetricConfigs") or ()
    if len(datasets) != 1:
        raise EvaluationProviderResultInvalid("Bedrock result did not contain one dataset")
    dataset = (datasets[0].get("dataset") or {}).get("datasetLocation") or {}
    if dataset.get("s3Uri") != spec.dataset_s3_uri:
        raise EvaluationProviderResultInvalid("Bedrock result dataset did not match the request")
    models = (terminal.get("inferenceConfig") or {}).get("models") or ()
    target_ids = {
        (item.get("bedrockModel") or {}).get("modelIdentifier")
        for item in models
        if isinstance(item, dict)
    }
    if spec.target_model_id not in target_ids:
        raise EvaluationProviderResultInvalid("Bedrock target model did not match the request")
    evaluator_models = (automated.get("evaluatorModelConfig") or {}).get(
        "bedrockEvaluatorModels"
    ) or ()
    evaluator_ids = {
        item.get("modelIdentifier") for item in evaluator_models if isinstance(item, dict)
    }
    if spec.evaluator_model_id not in evaluator_ids:
        raise EvaluationProviderResultInvalid("Bedrock evaluator model did not match the request")
