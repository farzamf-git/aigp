"""Generic AgentCore batch-evaluation execution over injected clients and polling."""

from __future__ import annotations

from collections.abc import Callable
from datetime import datetime
from typing import Any, Literal

from pydantic import Field, model_validator

from agentic_harness.governance.evaluation.contracts.immutability import (
    DeepImmutableSchema as ImmutableSchema,
)
from agentic_harness.governance.evaluation.contracts.models import (
    EvaluationRun,
    EvaluationSubjectRef,
    RegressionBudget,
)
from agentic_harness.governance.evaluation.execution.jobs import JobRunner
from agentic_harness.governance.evaluation.providers.agentcore.subjects import (
    verify_agentcore_harness_subject,
)
from agentic_harness.governance.evaluation.providers.errors import EvaluationProviderResultInvalid
from agentic_harness.governance.evaluation.providers.names import managed_name
from agentic_harness.governance.evaluation.providers.normalization import (
    evaluation_run_from_agentcore,
)


class AgentCoreBatchEvaluationSpec(ImmutableSchema):
    """Host-supplied policy for one AgentCore batch evaluation."""

    name: str = Field(min_length=1, max_length=128)
    log_group_names: tuple[str, ...]
    service_names: tuple[str, ...]
    session_ids: tuple[str, ...] = ()
    session_binding_prefix: str | None = None
    evaluator_ids: tuple[str, ...]
    online_evaluation_config_arn: str | None = None
    online_start_time: datetime | None = None
    online_end_time: datetime | None = None
    insight_ids: tuple[str, ...] = ()
    kms_key_arn: str | None = None
    result_log_group_name: str | None = Field(default=None, min_length=1)
    thresholds: dict[str, float] = Field(default_factory=dict)
    budget: RegressionBudget | None = None
    max_attempts: int = Field(default=60, ge=1)
    poll_interval_seconds: float = Field(default=10.0, gt=0)
    tags: dict[str, str] = Field(default_factory=dict)
    subject: EvaluationSubjectRef | None = None


class AgentCoreBatchReference(ImmutableSchema):
    """Exact managed batch identity and its CloudWatch result destination."""

    batch_evaluation_id: str = Field(min_length=1, max_length=256)
    batch_evaluation_arn: str = Field(min_length=1, max_length=2048)
    log_group_name: str | None = Field(default=None, min_length=1)
    log_stream_name: str | None = Field(default=None, min_length=1)
    metrics_namespace: str | None = Field(default=None, min_length=1)
    result_destination: Literal["DEDICATED_LOG_GROUP", "SOURCE_LOG_GROUP"] | None = None

    @model_validator(mode="after")
    def _cloudwatch_stream_is_complete(self) -> AgentCoreBatchReference:
        if bool(self.log_group_name) != bool(self.log_stream_name):
            raise ValueError("AgentCore batch output requires both CloudWatch log group and stream")
        return self


def run_agentcore_batch_evaluation(
    spec: AgentCoreBatchEvaluationSpec,
    *,
    adapter: Any,
    run_job: JobRunner,
    sleep: Callable[[float], None] | None = None,
    on_batch_reference: Callable[[AgentCoreBatchReference], None] | None = None,
) -> EvaluationRun:
    """Launch, poll, normalize, and gate one AgentCore batch evaluation."""

    has_logs = bool(spec.log_group_names and spec.service_names)
    has_online_source = spec.online_evaluation_config_arn is not None
    if has_logs == has_online_source:
        raise ValueError(
            "configure exactly one AgentCore source: CloudWatch Logs or online evaluation"
        )
    if len(spec.service_names) > 1:
        raise ValueError("AgentCore batch evaluation supports exactly one service name")
    if len(spec.log_group_names) > 10:
        raise ValueError("AgentCore batch evaluation supports at most ten explicit log groups")
    if len(spec.evaluator_ids) > 10 or len(spec.insight_ids) > 10:
        raise ValueError("AgentCore supports at most ten evaluators and ten insights")
    if not has_online_source and bool(spec.evaluator_ids) == bool(spec.insight_ids):
        raise ValueError("configure exactly one AgentCore analysis mode: evaluators or insights")
    expected_subject_service = None
    if spec.subject is not None:
        expected_subject_service = verify_agentcore_harness_subject(
            spec.subject,
            adapter=adapter,
        )
    if expected_subject_service is not None:
        if has_online_source:
            raise EvaluationProviderResultInvalid(
                "exact Harness certification requires an explicit CloudWatch session source"
            )
        if spec.service_names != (expected_subject_service,):
            raise EvaluationProviderResultInvalid(
                "Harness trace service name does not match the exact endpoint"
            )
        if not spec.session_ids:
            raise EvaluationProviderResultInvalid(
                "exact Harness certification requires explicit invocation session ids"
            )
        if not spec.session_binding_prefix or any(
            not session_id.startswith(spec.session_binding_prefix)
            for session_id in spec.session_ids
        ):
            raise EvaluationProviderResultInvalid(
                "Harness sessions lack the run-scoped subject provenance binding"
            )
    if len(spec.session_ids) > 500:
        raise ValueError("AgentCore batch evaluation supports at most 500 session ids")
    if has_online_source and not (spec.online_start_time and spec.online_end_time):
        raise ValueError("online evaluation sources require an exact time range")
    if has_online_source and spec.online_start_time >= spec.online_end_time:
        raise ValueError("online evaluation time range must end after it starts")

    latest_reference: AgentCoreBatchReference | None = None

    def publish_reference(
        response: dict[str, Any],
        *,
        require_identity: bool = False,
    ) -> None:
        nonlocal latest_reference
        batch_id = str(
            response.get("batchEvaluationId")
            or (latest_reference.batch_evaluation_id if latest_reference else "")
        )
        batch_arn = str(
            response.get("batchEvaluationArn")
            or (latest_reference.batch_evaluation_arn if latest_reference else "")
        )
        if not batch_id or not batch_arn:
            if require_identity:
                raise RuntimeError("AgentCore batch launch omitted its exact evaluation id or ARN")
            return
        cloudwatch = (response.get("outputConfig") or {}).get("cloudWatchConfig") or {}
        log_group_name = (
            str(cloudwatch.get("logGroupName"))
            if cloudwatch.get("logGroupName")
            else (latest_reference.log_group_name if latest_reference else None)
        )
        log_stream_name = (
            str(cloudwatch.get("logStreamName"))
            if cloudwatch.get("logStreamName")
            else (latest_reference.log_stream_name if latest_reference else None)
        )
        if bool(log_group_name) != bool(log_stream_name):
            log_group_name = latest_reference.log_group_name if latest_reference else None
            log_stream_name = latest_reference.log_stream_name if latest_reference else None
        candidate = AgentCoreBatchReference(
            batch_evaluation_id=batch_id,
            batch_evaluation_arn=batch_arn,
            log_group_name=log_group_name,
            log_stream_name=log_stream_name,
            metrics_namespace=(
                str(cloudwatch.get("metricsNamespace"))
                if cloudwatch.get("metricsNamespace")
                else (latest_reference.metrics_namespace if latest_reference else None)
            ),
            result_destination=(
                str(cloudwatch.get("resultDestination"))
                if cloudwatch.get("resultDestination")
                else (latest_reference.result_destination if latest_reference else None)
            ),
        )
        if candidate != latest_reference:
            latest_reference = candidate
            if on_batch_reference is not None:
                on_batch_reference(candidate)

    def launch() -> str:
        source = (
            {
                "onlineEvaluationConfigSource": {
                    "onlineEvaluationConfigArn": spec.online_evaluation_config_arn,
                    "timeRange": {
                        "startTime": spec.online_start_time,
                        "endTime": spec.online_end_time,
                    },
                }
            }
            if has_online_source
            else {
                "cloudWatchLogs": {
                    "logGroupNames": list(spec.log_group_names),
                    "serviceNames": list(spec.service_names),
                    **(
                        {"filterConfig": {"sessionIds": list(spec.session_ids)}}
                        if spec.session_ids
                        else {}
                    ),
                }
            }
        )
        request: dict[str, Any] = {
            "batchEvaluationName": managed_name(spec.name),
            "dataSourceConfig": source,
            "outputConfig": {
                "cloudWatchConfig": {
                    "resultDestination": (
                        "DEDICATED_LOG_GROUP" if spec.result_log_group_name else "SOURCE_LOG_GROUP"
                    ),
                    **(
                        {"logGroupName": spec.result_log_group_name}
                        if spec.result_log_group_name
                        else {}
                    ),
                }
            },
        }
        if spec.session_ids:
            request["evaluationMetadata"] = {
                "sessionMetadata": [{"sessionId": session_id} for session_id in spec.session_ids]
            }
        if spec.evaluator_ids and not has_online_source:
            request["evaluators"] = [{"evaluatorId": item} for item in spec.evaluator_ids]
        if spec.insight_ids and not has_online_source:
            request["insights"] = [{"insightId": item} for item in spec.insight_ids]
        if spec.kms_key_arn:
            request["kmsKeyArn"] = spec.kms_key_arn
        if spec.tags:
            request["tags"] = dict(spec.tags)
        response = adapter.start_batch_evaluation(request)
        identifier = response.get("batchEvaluationId")
        if not identifier:
            raise RuntimeError("AgentCore did not return batchEvaluationId")
        publish_reference(response, require_identity=on_batch_reference is not None)
        return str(identifier)

    def poll(identifier: str) -> dict[str, Any]:
        response = adapter.get_batch_evaluation({"batchEvaluationId": identifier})
        publish_reference(response)
        return response

    kwargs: dict[str, Any] = {
        "launch": launch,
        "poll": poll,
        "status_of": lambda response: str(response.get("status", "")),
        "success_states": {"completed"},
        "failure_states": {
            "completed_with_errors",
            "failed",
            "stopping",
            "stopped",
            "deleting",
        },
        "max_attempts": spec.max_attempts,
        "poll_interval_s": spec.poll_interval_seconds,
    }
    if sleep is not None:
        kwargs["sleep"] = sleep
    terminal = run_job(**kwargs)
    _require_complete_batch(terminal)
    if spec.subject is not None:
        verify_agentcore_harness_subject(spec.subject, adapter=adapter)
    batch_id = str(terminal.get("batchEvaluationId") or "")
    batch_arn = str(terminal.get("batchEvaluationArn") or "")
    attributes: dict[str, Any] = {}
    if batch_id and batch_arn:
        attributes.update(
            {
                "batch_evaluation_id": batch_id,
                "batch_evaluation_arn": batch_arn,
            }
        )
    if spec.subject is not None:
        attributes.update(
            {
                "evaluation_subject_kind": spec.subject.kind.value,
                "evaluation_subject_version": spec.subject.version,
                "evaluation_subject_ref": spec.subject.evidence_ref.value,
                "evaluation_subject_endpoint_pinned": spec.subject.endpoint_arn is not None,
                "evaluation_subject_binding_verified": True,
                "evaluation_session_provenance_verified": True,
            }
        )
    return evaluation_run_from_agentcore(
        terminal,
        evaluation_name=spec.name,
        thresholds=spec.thresholds,
        budget=spec.budget,
        attributes=attributes,
    )


def _require_complete_batch(terminal: dict[str, Any]) -> None:
    """Reject partial AgentCore jobs even if a caller supplied a permissive runner."""

    status = str(terminal.get("status", "")).upper()
    if status != "COMPLETED":
        raise EvaluationProviderResultInvalid(
            f"AgentCore batch evaluation ended in {status or 'UNKNOWN'}"
        )
    results = terminal.get("evaluationResults")
    if not isinstance(results, dict):
        raise EvaluationProviderResultInvalid(
            "AgentCore batch evaluation omitted evaluationResults"
        )
    completed = int(results.get("numberOfSessionsCompleted") or 0)
    in_progress = int(results.get("numberOfSessionsInProgress") or 0)
    failed = int(results.get("numberOfSessionsFailed") or 0)
    ignored = int(results.get("numberOfSessionsIgnored") or 0)
    total = int(results.get("totalNumberOfSessions") or 0)
    if total <= 0 or completed != total or in_progress or failed or ignored:
        raise EvaluationProviderResultInvalid(
            "AgentCore batch evaluation did not complete every session successfully"
        )
    summaries = results.get("evaluatorSummaries")
    if not isinstance(summaries, list) or not summaries:
        raise EvaluationProviderResultInvalid(
            "AgentCore batch evaluation omitted evaluator summaries"
        )
    for summary in summaries:
        if not isinstance(summary, dict):
            raise EvaluationProviderResultInvalid("AgentCore evaluator summary is invalid")
        if int(summary.get("totalEvaluated") or 0) != total or int(summary.get("totalFailed") or 0):
            raise EvaluationProviderResultInvalid(
                "AgentCore evaluator summary is incomplete or contains failures"
            )
