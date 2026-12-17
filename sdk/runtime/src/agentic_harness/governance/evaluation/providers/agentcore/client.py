"""Thin adapter over confirmed Amazon Bedrock AgentCore evaluation operations.

Clients are injected and reused. Request mappings are forwarded unchanged so
this package does not guess or duplicate the nested AWS service model.
"""

from __future__ import annotations

from collections.abc import Mapping
from typing import Any, Protocol

Request = Mapping[str, Any]
Response = dict[str, Any]


class AgentCoreDataClient(Protocol):
    """Structural type for the AgentCore evaluation data-plane client."""

    def evaluate(self, **kwargs: Any) -> Response: ...

    def start_batch_evaluation(self, **kwargs: Any) -> Response: ...

    def get_batch_evaluation(self, **kwargs: Any) -> Response: ...

    def list_batch_evaluations(self, **kwargs: Any) -> Response: ...

    def stop_batch_evaluation(self, **kwargs: Any) -> Response: ...

    def delete_batch_evaluation(self, **kwargs: Any) -> Response: ...

    def start_recommendation(self, **kwargs: Any) -> Response: ...

    def get_recommendation(self, **kwargs: Any) -> Response: ...

    def list_recommendations(self, **kwargs: Any) -> Response: ...

    def delete_recommendation(self, **kwargs: Any) -> Response: ...

    def create_ab_test(self, **kwargs: Any) -> Response: ...

    def get_ab_test(self, **kwargs: Any) -> Response: ...

    def list_ab_tests(self, **kwargs: Any) -> Response: ...

    def update_ab_test(self, **kwargs: Any) -> Response: ...

    def delete_ab_test(self, **kwargs: Any) -> Response: ...


class AgentCoreControlClient(Protocol):
    """Structural type for the AgentCore evaluation control-plane client."""

    def create_evaluator(self, **kwargs: Any) -> Response: ...

    def get_evaluator(self, **kwargs: Any) -> Response: ...

    def list_evaluators(self, **kwargs: Any) -> Response: ...

    def update_evaluator(self, **kwargs: Any) -> Response: ...

    def delete_evaluator(self, **kwargs: Any) -> Response: ...

    def create_online_evaluation_config(self, **kwargs: Any) -> Response: ...

    def get_online_evaluation_config(self, **kwargs: Any) -> Response: ...

    def list_online_evaluation_configs(self, **kwargs: Any) -> Response: ...

    def update_online_evaluation_config(self, **kwargs: Any) -> Response: ...

    def delete_online_evaluation_config(self, **kwargs: Any) -> Response: ...

    def create_configuration_bundle(self, **kwargs: Any) -> Response: ...

    def get_configuration_bundle(self, **kwargs: Any) -> Response: ...

    def get_configuration_bundle_version(self, **kwargs: Any) -> Response: ...

    def list_configuration_bundles(self, **kwargs: Any) -> Response: ...

    def list_configuration_bundle_versions(self, **kwargs: Any) -> Response: ...

    def update_configuration_bundle(self, **kwargs: Any) -> Response: ...

    def delete_configuration_bundle(self, **kwargs: Any) -> Response: ...

    def create_dataset(self, **kwargs: Any) -> Response: ...

    def get_dataset(self, **kwargs: Any) -> Response: ...

    def list_datasets(self, **kwargs: Any) -> Response: ...

    def delete_dataset(self, **kwargs: Any) -> Response: ...

    def get_harness(self, **kwargs: Any) -> Response: ...

    def get_harness_endpoint(self, **kwargs: Any) -> Response: ...

    def list_tags_for_resource(self, **kwargs: Any) -> Response: ...


class AgentCoreEvaluationAdapter:
    """Forward evaluation requests to injected AgentCore clients."""

    def __init__(
        self,
        *,
        data_client: AgentCoreDataClient | None = None,
        control_client: AgentCoreControlClient | None = None,
    ) -> None:
        if data_client is None and control_client is None:
            raise ValueError("at least one AgentCore client is required")
        self._data = data_client
        self._control = control_client

    def _data_call(self, operation: str, request: Request) -> Response:
        if self._data is None:
            raise RuntimeError("AgentCore data-plane client was not configured")
        return getattr(self._data, operation)(**dict(request))

    def _control_call(self, operation: str, request: Request) -> Response:
        if self._control is None:
            raise RuntimeError("AgentCore control-plane client was not configured")
        return getattr(self._control, operation)(**dict(request))

    def evaluate(self, request: Request) -> Response:
        return self._data_call("evaluate", request)

    def start_batch_evaluation(self, request: Request) -> Response:
        return self._data_call("start_batch_evaluation", request)

    def get_batch_evaluation(self, request: Request) -> Response:
        return self._data_call("get_batch_evaluation", request)

    def list_batch_evaluations(self, request: Request) -> Response:
        return self._data_call("list_batch_evaluations", request)

    def stop_batch_evaluation(self, request: Request) -> Response:
        return self._data_call("stop_batch_evaluation", request)

    def delete_batch_evaluation(self, request: Request) -> Response:
        return self._data_call("delete_batch_evaluation", request)

    def start_recommendation(self, request: Request) -> Response:
        return self._data_call("start_recommendation", request)

    def get_recommendation(self, request: Request) -> Response:
        return self._data_call("get_recommendation", request)

    def list_recommendations(self, request: Request) -> Response:
        return self._data_call("list_recommendations", request)

    def delete_recommendation(self, request: Request) -> Response:
        return self._data_call("delete_recommendation", request)

    def create_ab_test(self, request: Request) -> Response:
        return self._data_call("create_ab_test", request)

    def get_ab_test(self, request: Request) -> Response:
        return self._data_call("get_ab_test", request)

    def list_ab_tests(self, request: Request) -> Response:
        return self._data_call("list_ab_tests", request)

    def update_ab_test(self, request: Request) -> Response:
        return self._data_call("update_ab_test", request)

    def delete_ab_test(self, request: Request) -> Response:
        return self._data_call("delete_ab_test", request)

    def create_evaluator(self, request: Request) -> Response:
        return self._control_call("create_evaluator", request)

    def get_evaluator(self, request: Request) -> Response:
        return self._control_call("get_evaluator", request)

    def list_evaluators(self, request: Request) -> Response:
        return self._control_call("list_evaluators", request)

    def update_evaluator(self, request: Request) -> Response:
        return self._control_call("update_evaluator", request)

    def delete_evaluator(self, request: Request) -> Response:
        return self._control_call("delete_evaluator", request)

    def create_online_evaluation_config(self, request: Request) -> Response:
        return self._control_call("create_online_evaluation_config", request)

    def get_online_evaluation_config(self, request: Request) -> Response:
        return self._control_call("get_online_evaluation_config", request)

    def list_online_evaluation_configs(self, request: Request) -> Response:
        return self._control_call("list_online_evaluation_configs", request)

    def update_online_evaluation_config(self, request: Request) -> Response:
        return self._control_call("update_online_evaluation_config", request)

    def delete_online_evaluation_config(self, request: Request) -> Response:
        return self._control_call("delete_online_evaluation_config", request)

    def create_configuration_bundle(self, request: Request) -> Response:
        return self._control_call("create_configuration_bundle", request)

    def get_configuration_bundle(self, request: Request) -> Response:
        return self._control_call("get_configuration_bundle", request)

    def get_configuration_bundle_version(self, request: Request) -> Response:
        return self._control_call("get_configuration_bundle_version", request)

    def list_configuration_bundles(self, request: Request) -> Response:
        return self._control_call("list_configuration_bundles", request)

    def list_configuration_bundle_versions(self, request: Request) -> Response:
        return self._control_call("list_configuration_bundle_versions", request)

    def update_configuration_bundle(self, request: Request) -> Response:
        return self._control_call("update_configuration_bundle", request)

    def delete_configuration_bundle(self, request: Request) -> Response:
        return self._control_call("delete_configuration_bundle", request)

    def create_dataset(self, request: Request) -> Response:
        return self._control_call("create_dataset", request)

    def get_dataset(self, request: Request) -> Response:
        return self._control_call("get_dataset", request)

    def list_datasets(self, request: Request) -> Response:
        return self._control_call("list_datasets", request)

    def delete_dataset(self, request: Request) -> Response:
        return self._control_call("delete_dataset", request)

    def get_harness(self, request: Request) -> Response:
        return self._control_call("get_harness", request)

    def get_harness_endpoint(self, request: Request) -> Response:
        return self._control_call("get_harness_endpoint", request)

    def list_tags_for_resource(self, request: Request) -> Response:
        return self._control_call("list_tags_for_resource", request)


class BedrockEvaluationClient(Protocol):
    """Structural type for the Bedrock model-evaluation-job client."""

    def create_evaluation_job(self, **kwargs: Any) -> Response: ...

    def get_evaluation_job(self, **kwargs: Any) -> Response: ...

    def list_evaluation_jobs(self, **kwargs: Any) -> Response: ...

    def stop_evaluation_job(self, **kwargs: Any) -> Response: ...

    def batch_delete_evaluation_job(self, **kwargs: Any) -> Response: ...

    def list_tags_for_resource(self, **kwargs: Any) -> Response: ...


class BedrockEvaluationAdapter:
    """Forward Bedrock model-evaluation-job requests to an injected client.

    Bedrock ``CreateEvaluationJob`` runs an offline, dataset-driven job (automatic,
    LLM-as-a-judge, or custom metrics) and writes scores to S3. This adapter is a
    thin pass-through: the caller owns the nested request shape and, when a job is
    terminal, fetches and parses its S3 output; the normalizers in
    :mod:`agentic_harness.governance.evaluation.providers.normalization` turn that parsed result into an EvaluationRun.
    """

    def __init__(self, client: BedrockEvaluationClient) -> None:
        self._client = client

    def create_evaluation_job(self, request: Request) -> Response:
        return self._client.create_evaluation_job(**dict(request))

    def get_evaluation_job(self, request: Request) -> Response:
        return self._client.get_evaluation_job(**dict(request))

    def list_evaluation_jobs(self, request: Request) -> Response:
        return self._client.list_evaluation_jobs(**dict(request))

    def stop_evaluation_job(self, request: Request) -> Response:
        return self._client.stop_evaluation_job(**dict(request))

    def batch_delete_evaluation_job(self, request: Request) -> Response:
        return self._client.batch_delete_evaluation_job(**dict(request))
