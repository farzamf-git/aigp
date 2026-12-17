"""Portable creation-time ownership recording for managed evaluation resources."""

from __future__ import annotations

import hashlib
import json
from collections.abc import Callable, Mapping
from typing import Any, Protocol, runtime_checkable

from agentic_harness.governance.evaluation.lifecycle.models import (
    EvaluationResourceKind,
    EvaluationResourceRef,
)


@runtime_checkable
class EvaluationOwnershipStore(Protocol):
    """Persist one exact managed-resource reference before it can escape."""

    @property
    def ownership_tags(self) -> Mapping[str, str]: ...

    def record(self, resource: EvaluationResourceRef) -> None: ...

    def remove(self, resource: EvaluationResourceRef) -> None: ...


@runtime_checkable
class EvaluationResourceCompensator(Protocol):
    """Boundedly reach terminal deletion for one exact managed resource."""

    def __call__(self, resource: EvaluationResourceRef) -> None: ...


def _owner_tags(request: Mapping[str, Any], field: str = "tags") -> dict[str, str]:
    raw = request.get(field) or {}
    if field == "jobTags":
        tags = {
            str(item["key"]): str(item["value"])
            for item in raw
            if isinstance(item, Mapping) and item.get("key") and item.get("value")
        }
    else:
        tags = {str(key): str(value) for key, value in dict(raw).items()}
    required = {"project", "environment", "managed-by"}
    if not required.issubset(tags):
        raise ValueError("managed evaluation creation requires project/environment/managed-by tags")
    return tags


def _required(response: Mapping[str, Any], key: str) -> str:
    value = response.get(key)
    if not value:
        raise RuntimeError(f"managed evaluation response omitted {key}")
    return str(value)


def _governed_request(
    request: Mapping[str, Any],
    *,
    store: EvaluationOwnershipStore,
    token_field: str,
    tag_field: str = "tags",
) -> dict[str, Any]:
    governed = dict(request)
    tags = _owner_tags(governed, tag_field)
    expected = {str(key): str(value) for key, value in store.ownership_tags.items()}
    if any(tags.get(key) != value for key, value in expected.items()):
        raise ValueError("managed evaluation request does not match the ownership store")
    if not governed.get(token_field):
        encoded = json.dumps(
            governed,
            sort_keys=True,
            separators=(",", ":"),
            default=str,
        ).encode()
        governed[token_field] = hashlib.sha256(encoded).hexdigest()
    return governed


class OwnershipRecordingAgentCoreAdapter:
    """Record exact AgentCore ownership or invoke bounded lifecycle compensation."""

    def __init__(
        self,
        delegate: Any,
        store: EvaluationOwnershipStore,
        *,
        compensate: EvaluationResourceCompensator,
    ) -> None:
        self._delegate = delegate
        self._store = store
        self._compensate = compensate

    def __getattr__(self, name: str) -> Any:
        return getattr(self._delegate, name)

    def _record(
        self,
        *,
        kind: EvaluationResourceKind,
        request: Mapping[str, Any],
        response: Mapping[str, Any],
        id_key: str,
        arn_key: str,
        name_key: str,
        response_name_key: str | None = None,
        dataset_version: str | None = None,
        cloudwatch_log_group_name: str | None = None,
        cloudwatch_log_stream_name: str | None = None,
        cloudwatch_result_destination: str | None = None,
    ) -> EvaluationResourceRef:
        tags = _owner_tags(request)
        name = response.get(response_name_key) if response_name_key else None
        name = name or request.get(name_key)
        resource = EvaluationResourceRef(
            kind=kind,
            resource_id=_required(response, id_key),
            resource_arn=_required(response, arn_key),
            ownership_name=str(name) if name else None,
            resource_tags=tags,
            dataset_version=dataset_version,
            cloudwatch_log_group_name=cloudwatch_log_group_name,
            cloudwatch_log_stream_name=cloudwatch_log_stream_name,
            cloudwatch_result_destination=cloudwatch_result_destination,
        )
        try:
            self._store.record(resource)
        except Exception as error:
            try:
                self._compensate(resource)
            except Exception as compensation_error:
                raise RuntimeError(
                    "evaluation ownership persistence and compensating deletion failed; "
                    "exact owner-tag reconciliation is required"
                ) from ExceptionGroup(
                    "ownership persistence failure",
                    [error, compensation_error],
                )
            raise RuntimeError(
                "evaluation ownership persistence failed; created resource was compensated"
            ) from error
        return resource

    def start_batch_evaluation(self, request: Mapping[str, Any]) -> dict[str, Any]:
        request = _governed_request(
            request,
            store=self._store,
            token_field="clientToken",
        )
        response = self._delegate.start_batch_evaluation(request)
        cloudwatch = (response.get("outputConfig") or {}).get("cloudWatchConfig") or {}
        log_group_name = str(cloudwatch["logGroupName"]) if cloudwatch.get("logGroupName") else None
        log_stream_name = (
            str(cloudwatch["logStreamName"]) if cloudwatch.get("logStreamName") else None
        )
        if bool(log_group_name) != bool(log_stream_name):
            log_group_name = None
            log_stream_name = None
        self._record(
            kind=EvaluationResourceKind.BATCH_EVALUATION,
            request=request,
            response=response,
            id_key="batchEvaluationId",
            arn_key="batchEvaluationArn",
            name_key="batchEvaluationName",
            response_name_key="batchEvaluationName",
            cloudwatch_log_group_name=log_group_name,
            cloudwatch_log_stream_name=log_stream_name,
            cloudwatch_result_destination=(
                str(cloudwatch["resultDestination"])
                if cloudwatch.get("resultDestination")
                else None
            ),
        )
        return response

    def start_recommendation(self, request: Mapping[str, Any]) -> dict[str, Any]:
        request = _governed_request(
            request,
            store=self._store,
            token_field="clientToken",
        )
        response = self._delegate.start_recommendation(request)
        self._record(
            kind=EvaluationResourceKind.RECOMMENDATION,
            request=request,
            response=response,
            id_key="recommendationId",
            arn_key="recommendationArn",
            name_key="name",
            response_name_key="name",
        )
        return response

    def create_ab_test(self, request: Mapping[str, Any]) -> dict[str, Any]:
        request = _governed_request(
            request,
            store=self._store,
            token_field="clientToken",
        )
        response = self._delegate.create_ab_test(request)
        self._record(
            kind=EvaluationResourceKind.AB_TEST,
            request=request,
            response=response,
            id_key="abTestId",
            arn_key="abTestArn",
            name_key="name",
            response_name_key="name",
        )
        return response

    def create_evaluator(self, request: Mapping[str, Any]) -> dict[str, Any]:
        request = _governed_request(
            request,
            store=self._store,
            token_field="clientToken",
        )
        response = self._delegate.create_evaluator(request)
        self._record(
            kind=EvaluationResourceKind.EVALUATOR,
            request=request,
            response=response,
            id_key="evaluatorId",
            arn_key="evaluatorArn",
            name_key="evaluatorName",
        )
        return response

    def create_online_evaluation_config(self, request: Mapping[str, Any]) -> dict[str, Any]:
        request = _governed_request(
            request,
            store=self._store,
            token_field="clientToken",
        )
        response = self._delegate.create_online_evaluation_config(request)
        self._record(
            kind=EvaluationResourceKind.ONLINE_CONFIG,
            request=request,
            response=response,
            id_key="onlineEvaluationConfigId",
            arn_key="onlineEvaluationConfigArn",
            name_key="onlineEvaluationConfigName",
        )
        return response

    def create_configuration_bundle(self, request: Mapping[str, Any]) -> dict[str, Any]:
        request = _governed_request(
            request,
            store=self._store,
            token_field="clientToken",
        )
        response = self._delegate.create_configuration_bundle(request)
        self._record(
            kind=EvaluationResourceKind.CONFIGURATION_BUNDLE,
            request=request,
            response=response,
            id_key="bundleId",
            arn_key="bundleArn",
            name_key="bundleName",
        )
        return response

    def create_dataset(self, request: Mapping[str, Any]) -> dict[str, Any]:
        request = _governed_request(
            request,
            store=self._store,
            token_field="clientToken",
        )
        response = self._delegate.create_dataset(request)
        self._record(
            kind=EvaluationResourceKind.DATASET,
            request=request,
            response=response,
            id_key="datasetId",
            arn_key="datasetArn",
            name_key="datasetName",
            dataset_version=(
                str(response["datasetVersion"]) if response.get("datasetVersion") else None
            ),
        )
        return response


class OwnershipRecordingBedrockAdapter:
    """Decorate Bedrock model-evaluation creation with exact ownership recording."""

    def __init__(
        self,
        delegate: Any,
        store: EvaluationOwnershipStore,
        *,
        compensate: Callable[[EvaluationResourceRef], None],
    ) -> None:
        self._delegate = delegate
        self._store = store
        self._compensate = compensate

    def __getattr__(self, name: str) -> Any:
        return getattr(self._delegate, name)

    def create_evaluation_job(self, request: Mapping[str, Any]) -> dict[str, Any]:
        request = _governed_request(
            request,
            store=self._store,
            token_field="clientRequestToken",
            tag_field="jobTags",
        )
        tags = _owner_tags(request, "jobTags")
        response = self._delegate.create_evaluation_job(request)
        arn = _required(response, "jobArn")
        resource = EvaluationResourceRef(
            kind=EvaluationResourceKind.BEDROCK_EVALUATION_JOB,
            resource_id=arn.rsplit("/", 1)[-1],
            resource_arn=arn,
            ownership_name=str(request.get("jobName") or "") or None,
            resource_tags=tags,
            output_s3_uri=str((request.get("outputDataConfig") or {}).get("s3Uri") or "") or None,
        )
        try:
            self._store.record(resource)
        except Exception as error:
            try:
                self._compensate(resource)
            except Exception as compensation_error:
                raise RuntimeError(
                    "Bedrock evaluation ownership persistence and compensation failed; "
                    "exact owner-tag reconciliation is required"
                ) from ExceptionGroup(
                    "ownership persistence failure",
                    [error, compensation_error],
                )
            raise RuntimeError(
                "Bedrock evaluation ownership persistence failed; job was compensated"
            ) from error
        return response


__all__ = [
    "EvaluationOwnershipStore",
    "EvaluationResourceCompensator",
    "OwnershipRecordingAgentCoreAdapter",
    "OwnershipRecordingBedrockAdapter",
]
