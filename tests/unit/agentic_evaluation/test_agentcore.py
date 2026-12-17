"""Tests for exact-operation, injected-client AgentCore forwarding."""

import pytest

from agentic_harness.governance.evaluation import AgentCoreEvaluationAdapter


class RecordingClient:
    def __init__(self):
        self.calls = []

    def __getattr__(self, operation):
        def call(**kwargs):
            self.calls.append((operation, kwargs))
            return {"operation": operation, "request": kwargs}

        return call


def test_data_plane_operations_forward_unchanged():
    client = RecordingClient()
    adapter = AgentCoreEvaluationAdapter(data_client=client)

    operations = (
        "evaluate",
        "start_batch_evaluation",
        "get_batch_evaluation",
        "list_batch_evaluations",
        "stop_batch_evaluation",
        "delete_batch_evaluation",
        "start_recommendation",
        "get_recommendation",
        "list_recommendations",
        "delete_recommendation",
        "create_ab_test",
        "get_ab_test",
        "list_ab_tests",
        "update_ab_test",
        "delete_ab_test",
    )
    for operation in operations:
        request = {"marker": operation, "nested": {"ownedBy": "caller"}}
        response = getattr(adapter, operation)(request)
        assert response["request"] == request

    assert [operation for operation, _ in client.calls] == list(operations)


def test_control_plane_operations_forward_unchanged():
    client = RecordingClient()
    adapter = AgentCoreEvaluationAdapter(control_client=client)

    operations = (
        "create_evaluator",
        "get_evaluator",
        "list_evaluators",
        "update_evaluator",
        "delete_evaluator",
        "create_online_evaluation_config",
        "get_online_evaluation_config",
        "list_online_evaluation_configs",
        "update_online_evaluation_config",
        "delete_online_evaluation_config",
        "create_configuration_bundle",
        "get_configuration_bundle",
        "get_configuration_bundle_version",
        "list_configuration_bundles",
        "list_configuration_bundle_versions",
        "update_configuration_bundle",
        "delete_configuration_bundle",
    )
    for operation in operations:
        request = {"marker": operation}
        assert getattr(adapter, operation)(request)["operation"] == operation

    assert [operation for operation, _ in client.calls] == list(operations)


def test_missing_plane_fails_without_client_creation():
    adapter = AgentCoreEvaluationAdapter(data_client=RecordingClient())
    with pytest.raises(RuntimeError, match="control-plane"):
        adapter.create_evaluator({"name": "quality"})


def test_at_least_one_client_is_required():
    with pytest.raises(ValueError, match="at least one"):
        AgentCoreEvaluationAdapter()
