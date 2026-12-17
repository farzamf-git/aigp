"""Reusable AgentCore shadow/canary campaign lifecycle."""

from __future__ import annotations

import time
from collections.abc import Callable, Mapping
from datetime import UTC, datetime
from typing import Any

from agentic_harness.governance.evaluation.campaigns.models import (
    CampaignBatchRef,
    CampaignHandle,
    CampaignMode,
    CampaignResult,
)
from agentic_harness.governance.evaluation.contracts.models import RegressionBudget, RunSummary
from agentic_harness.governance.evaluation.contracts.protocols import DatasetSource
from agentic_harness.governance.evaluation.execution.jobs import JobRunner
from agentic_harness.governance.evaluation.providers.agentcore.jobs import (
    AgentCoreBatchEvaluationSpec,
    AgentCoreBatchReference,
    run_agentcore_batch_evaluation,
)
from agentic_harness.governance.evaluation.providers.names import managed_name

_NON_PRODUCTION_SOURCES = frozenset({"synthetic", "shadow", "canary"})


def is_non_production_dataset(dataset: DatasetSource) -> bool:
    """Return whether a dataset explicitly opts into safe campaign use."""

    manifest = dataset.manifest()
    return manifest.source in _NON_PRODUCTION_SOURCES or bool(
        manifest.attributes.get("non_production")
    )


class ShadowCanaryCampaign:
    """Create, collect, gate, and delete an AgentCore online campaign."""

    def __init__(
        self,
        adapter: Any,
        *,
        run_job: JobRunner,
        teardown_poll_interval_seconds: float = 2.0,
        teardown_max_attempts: int = 60,
        sleep: Callable[[float], None] = time.sleep,
        now: Callable[[], datetime] = lambda: datetime.now(UTC),
    ) -> None:
        if teardown_poll_interval_seconds < 0 or teardown_max_attempts < 1:
            raise ValueError("campaign teardown polling must be non-negative and bounded")
        self._adapter = adapter
        self._run_job = run_job
        self._teardown_interval = teardown_poll_interval_seconds
        self._teardown_attempts = teardown_max_attempts
        self._sleep = sleep
        self._now = now
        self._campaigns: dict[str, CampaignHandle] = {}

    def launch(
        self,
        dataset: DatasetSource,
        *,
        mode: CampaignMode,
        evaluator_id: str,
        log_group_names: tuple[str, ...] = (),
        service_names: tuple[str, ...] = (),
        execution_role_arn: str | None = None,
        sampling_rate: float = 1.0,
        session_ids: tuple[str, ...] = (),
        resource_tags: Mapping[str, str] | None = None,
        kms_key_arn: str | None = None,
        result_log_group_name: str | None = None,
        extra_request: dict[str, Any] | None = None,
    ) -> CampaignHandle:
        """Create a campaign after enforcing non-production data and bounded sampling."""

        if not is_non_production_dataset(dataset):
            raise ValueError("refusing to launch a live campaign against a non-production dataset")
        if not 0.0 < sampling_rate <= 1.0:
            raise ValueError("sampling_rate must be within (0, 1]")
        if not log_group_names or not service_names or not execution_role_arn:
            raise ValueError("log_group_names, service_names, and execution_role_arn are required")
        manifest = dataset.manifest()
        started_at = self._now()
        ownership_tags = dict(resource_tags or {})
        for key in ("project", "environment", "managed-by"):
            if not ownership_tags.get(key):
                raise ValueError(f"resource_tags must include {key}")
        governed_tags = {
            **ownership_tags,
            "campaignMode": mode.value,
            "referenceDatasetName": manifest.name,
            "referenceDatasetVersion": manifest.version,
            "datasetExecuted": "false",
        }
        protected_fields = {
            "onlineEvaluationConfigName",
            "rule",
            "dataSourceConfig",
            "evaluators",
            "evaluationExecutionRoleArn",
            "enableOnCreate",
            "tags",
        }
        if protected_fields.intersection(extra_request or {}):
            raise ValueError("extra_request cannot replace governed campaign fields")
        request: dict[str, Any] = {
            "onlineEvaluationConfigName": managed_name(f"{manifest.name}_{mode.value}"),
            "rule": {"samplingConfig": {"samplingPercentage": sampling_rate * 100}},
            "dataSourceConfig": {
                "cloudWatchLogs": {
                    "logGroupNames": list(log_group_names),
                    "serviceNames": list(service_names),
                }
            },
            "evaluators": [{"evaluatorId": evaluator_id}],
            "evaluationExecutionRoleArn": execution_role_arn,
            "enableOnCreate": True,
            "outputConfig": {
                "cloudWatchConfig": {
                    "resultDestination": (
                        "DEDICATED_LOG_GROUP" if result_log_group_name else "SOURCE_LOG_GROUP"
                    ),
                    **({"logGroupName": result_log_group_name} if result_log_group_name else {}),
                }
            },
            "tags": governed_tags,
            **(extra_request or {}),
        }

        def create() -> str:
            response = self._adapter.create_online_evaluation_config(request)
            config_id = response.get("onlineEvaluationConfigId") or response.get("configId")
            if not config_id:
                raise RuntimeError("AgentCore did not return an online evaluation config id")
            return str(config_id)

        terminal = self._run_job(
            launch=create,
            poll=lambda identifier: self._adapter.get_online_evaluation_config(
                {"onlineEvaluationConfigId": identifier}
            ),
            status_of=lambda response: str(response.get("status", "")),
            success_states={"active"},
            failure_states={
                "create_failed",
                "update_failed",
                "delete_failed",
                "deleting",
            },
        )
        config_id = terminal.get("onlineEvaluationConfigId") or terminal.get("configId")
        config_arn = terminal.get("onlineEvaluationConfigArn")
        if not config_id or not config_arn:
            raise RuntimeError("active online evaluation config omitted its id or ARN")
        handle = CampaignHandle(
            config_id=str(config_id),
            config_arn=str(config_arn),
            mode=mode,
            dataset_name=manifest.name,
            dataset_version=manifest.version,
            started_at=started_at,
            session_ids=tuple(session_ids),
            ownership_tags=governed_tags,
            kms_key_arn=kms_key_arn,
            result_log_group_name=result_log_group_name,
        )
        self._campaigns[handle.config_id] = handle
        return handle

    def collect(
        self,
        campaign: CampaignHandle,
        dataset: DatasetSource,
        *,
        budget: RegressionBudget | None = None,
        baseline: RunSummary | None = None,
        ended_at: datetime | None = None,
        session_ids: tuple[str, ...] = (),
        on_checkpoint: Callable[[CampaignHandle], None] | None = None,
    ) -> CampaignResult:
        """Fetch, normalize, and gate scores without mutating the source dataset."""

        config = self._adapter.get_online_evaluation_config(
            {"onlineEvaluationConfigId": campaign.config_id}
        )
        config_arn = config.get("onlineEvaluationConfigArn")
        evaluator_ids = tuple(
            str(item["evaluatorId"])
            for item in config.get("evaluators") or ()
            if isinstance(item, dict) and item.get("evaluatorId")
        )
        if not config_arn or not evaluator_ids:
            raise RuntimeError("online evaluation configuration lacks ARN or evaluators")
        if str(config_arn) != campaign.config_arn:
            raise RuntimeError("campaign checkpoint does not match the online configuration ARN")
        manifest = dataset.manifest()
        if (campaign.dataset_name, campaign.dataset_version) != (
            manifest.name,
            manifest.version,
        ):
            raise RuntimeError("campaign reference dataset changed after launch")
        started_at = campaign.started_at
        session_ids = session_ids or campaign.session_ids
        ended_at = ended_at or self._now()
        if started_at.tzinfo is None or ended_at.tzinfo is None:
            raise ValueError("campaign timestamps must be timezone-aware")
        if ended_at <= started_at:
            raise ValueError("campaign collection window must end after launch")

        def remember_batch(reference: AgentCoreBatchReference) -> None:
            batch_ref = CampaignBatchRef(
                batch_evaluation_id=reference.batch_evaluation_id,
                batch_evaluation_arn=reference.batch_evaluation_arn,
                log_group_name=reference.log_group_name,
                log_stream_name=reference.log_stream_name,
                metrics_namespace=reference.metrics_namespace,
                result_destination=reference.result_destination,
            )
            current = self._campaigns.get(campaign.config_id, campaign)
            existing = {item.batch_evaluation_id: item for item in current.batch_evaluations}
            existing[batch_ref.batch_evaluation_id] = batch_ref
            updated_handle = current.model_copy(
                update={"batch_evaluations": tuple(existing.values())}
            )
            self._campaigns[campaign.config_id] = updated_handle
            if on_checkpoint is not None:
                on_checkpoint(updated_handle)

        run = run_agentcore_batch_evaluation(
            AgentCoreBatchEvaluationSpec(
                name=f"{manifest.name}_{campaign.mode.value}_{int(time.time())}",
                log_group_names=(),
                service_names=(),
                online_evaluation_config_arn=str(config_arn),
                online_start_time=started_at,
                online_end_time=ended_at,
                session_ids=tuple(session_ids),
                evaluator_ids=evaluator_ids,
                kms_key_arn=campaign.kms_key_arn,
                result_log_group_name=campaign.result_log_group_name,
                budget=budget,
                tags=dict(campaign.ownership_tags),
            ),
            adapter=self._adapter,
            run_job=self._run_job,
            on_batch_reference=remember_batch,
        )
        check = run.budget_check
        if baseline is not None and budget is not None:
            from agentic_harness.governance.evaluation.execution.runner import (
                check_regression_budget,
            )

            check = check_regression_budget(run.summary, budget, baseline=baseline)
        manifest = dataset.manifest()
        batch_ref = self._campaigns[campaign.config_id].batch_evaluations[-1]
        return CampaignResult(
            config_id=campaign.config_id,
            mode=campaign.mode,
            dataset_name=manifest.name,
            dataset_version=manifest.version,
            summary=run.summary,
            budget_check=check,
            attributes={
                "sampled_live_traffic": True,
                "batch_run_id": run.run_id,
                "online_source_time_range_verified": True,
                "run_session_count": len(session_ids),
                "reference_dataset_only": True,
                "dataset_executed": False,
                "batch_evaluation_ref": batch_ref.batch_evaluation_id,
            },
        )

    def checkpoint(self, config_id: str) -> CampaignHandle:
        """Return the latest immutable handle, including collected batch resources."""

        try:
            return self._campaigns[config_id]
        except KeyError as error:
            raise KeyError(f"unknown campaign {config_id}") from error

    def teardown(self, campaign: CampaignHandle | str) -> None:
        """Disable the temporary campaign, then wait until deletion is complete."""

        config_id = campaign.config_id if isinstance(campaign, CampaignHandle) else campaign
        request = {"onlineEvaluationConfigId": config_id}
        current = self._get_online_config_or_none(request)
        if current is None:
            return
        status = str(current.get("status", "")).upper()
        if status == "DELETING":
            self._wait_for_online_config(
                request,
                ready=lambda _response: False,
                failure_states={"DELETE_FAILED", "ERROR"},
                operation="delete",
                absence_is_success=True,
            )
            return
        if status in {"CREATING", "UPDATING"}:
            current = self._wait_for_online_config(
                request,
                ready=lambda response: str(response.get("status", "")).upper() == "ACTIVE",
                failure_states={
                    "CREATE_FAILED",
                    "UPDATE_FAILED",
                    "DELETE_FAILED",
                    "ERROR",
                },
                operation="become active before disable",
            )
            if current is None:
                return
        if str(current.get("executionStatus", "")).upper() != "DISABLED":
            self._adapter.update_online_evaluation_config(
                {**request, "executionStatus": "DISABLED"}
            )
            current = self._wait_for_online_config(
                request,
                ready=lambda response: (
                    str(response.get("status", "")).upper() == "ACTIVE"
                    and str(response.get("executionStatus", "")).upper() == "DISABLED"
                ),
                failure_states={"CREATE_FAILED", "UPDATE_FAILED", "DELETE_FAILED", "ERROR"},
                operation="disable",
            )
            if current is None:
                return
        self._adapter.delete_online_evaluation_config(request)
        self._wait_for_online_config(
            request,
            ready=lambda _response: False,
            failure_states={"DELETE_FAILED", "ERROR"},
            operation="delete",
            absence_is_success=True,
        )
        self._campaigns.pop(config_id, None)

    def _wait_for_online_config(
        self,
        request: dict[str, str],
        *,
        ready,
        failure_states: set[str],
        operation: str,
        absence_is_success: bool = False,
    ) -> dict[str, Any] | None:
        for attempt in range(self._teardown_attempts):
            response = self._get_online_config_or_none(request)
            if response is None:
                if absence_is_success:
                    return
                return None
            status = str(response.get("status", "")).upper()
            if status in failure_states:
                raise RuntimeError(f"online evaluation configuration {operation} failed")
            if ready(response):
                return response
            if attempt + 1 < self._teardown_attempts:
                self._sleep(self._teardown_interval)
        raise TimeoutError(f"online evaluation configuration did not {operation}")

    def _get_online_config_or_none(
        self,
        request: dict[str, str],
    ) -> dict[str, Any] | None:
        try:
            return self._adapter.get_online_evaluation_config(request)
        except Exception as error:
            if _is_not_found(error):
                return None
            raise


def _is_not_found(error: Exception) -> bool:
    code = str(getattr(error, "response", {}).get("Error", {}).get("Code", ""))
    return (
        type(error).__name__ == "ResourceNotFoundException" or code == "ResourceNotFoundException"
    )
