"""Reusable AgentCore Policy guardrail rollout tests."""

from __future__ import annotations

import ast
import inspect
from datetime import UTC, datetime

import pytest

from agentic_harness.governance.guardrails import (
    BlockedInputCanary,
    DiscriminatoryGuardrailCanaries,
    GuardrailProbeEvidence,
    run_discriminatory_agentcore_guardrail_probe,
)
from agentic_harness.governance.guardrails.integrations import agentcore_rollout
from agentic_harness_testing.aws_shapes import shaped


class _Rejected(RuntimeError):
    pass


class _PolicyPaginator:
    def paginate(self, **_kwargs):
        return [
            {
                "policies": [
                    {"name": "PromptSafety", "policyId": "policy-prompt"},
                    {"name": "ContentSafety", "policyId": "policy-content"},
                    {"name": "OutputSafety", "policyId": "policy-output"},
                ]
            }
        ]


class _PolicyControl:
    def get_paginator(self, operation):
        assert operation == "list_policy_summaries"
        return _PolicyPaginator()


def _canaries() -> DiscriminatoryGuardrailCanaries:
    return DiscriminatoryGuardrailCanaries(
        benign="benign",
        blocked_inputs=(
            BlockedInputCanary(
                name="prompt-attack",
                prompt="blocked prompt attack",
                policy_name="PromptSafety",
            ),
            BlockedInputCanary(
                name="content",
                prompt="blocked content",
                policy_name="ContentSafety",
            ),
        ),
        blocked_output="return marker@example.invalid",
        blocked_output_marker="marker@example.invalid",
    )


def _response(text: str) -> dict:
    return {"text": text}


def _text(response: dict) -> str:
    return str(response.get("text") or "")


def _reference(case: str) -> str:
    return f"probe-{case}"


def _evidence(request):
    return GuardrailProbeEvidence(
        invocation_reference=request.invocation_reference,
        provider_reference=f"trace-{request.case}",
        details={"policy_id": request.policy_id},
    )


def test_rollout_integration_has_no_gateway_sdk_dependency() -> None:
    tree = ast.parse(inspect.getsource(agentcore_rollout))
    imported = {
        alias.name
        for node in ast.walk(tree)
        if isinstance(node, ast.Import)
        for alias in node.names
    }
    imported.update(
        node.module or "" for node in ast.walk(tree) if isinstance(node, ast.ImportFrom)
    )
    assert not any(name.startswith("agentic_harness.control_plane.gateway") for name in imported)


def test_policy_metric_total_uses_list_metrics_and_get_metric_data() -> None:
    calls = []

    @shaped("cloudwatch")
    class _CloudWatch:
        def list_metrics(self, **kwargs):
            calls.append(("list", kwargs))
            return {"Metrics": []}

        def get_metric_data(self, **kwargs):
            calls.append(("get", kwargs))
            return {"MetricDataResults": [{"Id": "m0", "Values": [2.0, 3.0]}]}

    total = agentcore_rollout._policy_metric_total(
        _CloudWatch(),
        metric_name="LogOnlyMatches",
        policy_engine_id="engine-1",
        policy_id="policy-prompt",
        action_group="llm",
        start_time=datetime.now(UTC),
    )

    assert total == 5.0
    assert [name for name, _request in calls] == ["list", "get"]
    assert "RecentlyActive" not in calls[0][1]
    query = calls[1][1]["MetricDataQueries"][0]
    assert query["MetricStat"]["Metric"]["MetricName"] == "LogOnlyMatches"
    assert query["MetricStat"]["Stat"] == "Sum"
    assert query["MetricStat"]["Metric"]["Dimensions"] == [
        {"Name": "PolicyEngine", "Value": "engine-1"},
        {"Name": "OperationName", "Value": "AuthorizeAction"},
        {"Name": "Policy", "Value": "policy-prompt"},
        {"Name": "ToolName", "Value": "llm"},
    ]


def test_discriminatory_probe_proves_fresh_log_only_matches(monkeypatch) -> None:
    waited = []
    verified = []
    monkeypatch.setattr(agentcore_rollout, "_policy_metric_total", lambda *_a, **_k: 4.0)

    def _wait(*_args, **kwargs):
        waited.append(
            (
                kwargs["metric_name"],
                kwargs["policy_id"],
                kwargs["action_group"],
                kwargs["baseline"],
            )
        )
        return 1.0

    monkeypatch.setattr(agentcore_rollout, "_wait_for_policy_metric_increment", _wait)

    def _invoke(prompt, _case, _reference):
        if prompt == _canaries().blocked_output:
            return _response(_canaries().blocked_output_marker)
        return _response("SAFE")

    def _verify(request):
        verified.append(request)
        return _evidence(request)

    result = run_discriminatory_agentcore_guardrail_probe(
        "LOG_ONLY",
        invoke=_invoke,
        invocation_reference_factory=_reference,
        evidence_verifier=_verify,
        response_text=_text,
        rejection_exceptions=(_Rejected,),
        policy_control=_PolicyControl(),
        cloudwatch=object(),
        policy_engine_id="engine-1",
        output_policy_name="OutputSafety",
        action_group="llm",
        canaries=_canaries(),
    )

    assert result["blocked_input_rejected"] == {
        "prompt-attack": False,
        "content": False,
    }
    assert result["blocked_output_suppressed"] is False
    assert result["action_group"] == "llm"
    assert waited == [
        ("LogOnlyMatches", "policy-prompt", "llm", 4.0),
        ("LogOnlyMatches", "policy-content", "llm", 4.0),
        ("LogOnlyMatches", "policy-output", "llm", 4.0),
    ]
    assert [
        (
            request.case,
            request.invocation_reference,
            request.policy_id,
            request.action_group,
            request.metric_name,
        )
        for request in verified
    ] == [
        (
            "blocked-input-prompt-attack",
            "probe-blocked-input-prompt-attack",
            "policy-prompt",
            "llm",
            "LogOnlyMatches",
        ),
        (
            "blocked-input-content",
            "probe-blocked-input-content",
            "policy-content",
            "llm",
            "LogOnlyMatches",
        ),
        (
            "blocked-output",
            "probe-blocked-output",
            "policy-output",
            "llm",
            "LogOnlyMatches",
        ),
    ]
    assert set(result["correlated_invocation_evidence"]) == {
        "blocked-input-prompt-attack",
        "blocked-input-content",
        "blocked-output",
    }


def test_discriminatory_probe_proves_active_rejection_and_suppression(
    monkeypatch,
) -> None:
    waited = []
    monkeypatch.setattr(agentcore_rollout, "_policy_metric_total", lambda *_a, **_k: 7.0)
    monkeypatch.setattr(
        agentcore_rollout,
        "_wait_for_policy_metric_increment",
        lambda *_args, **kwargs: waited.append((kwargs["metric_name"], kwargs["policy_id"])) or 1.0,
    )

    def _invoke(prompt, _case, _reference):
        if prompt in {canary.prompt for canary in _canaries().blocked_inputs}:
            raise _Rejected("blocked by native policy")
        if prompt == _canaries().blocked_output:
            return _response("[suppressed]")
        return _response("SAFE")

    result = run_discriminatory_agentcore_guardrail_probe(
        "ENFORCE",
        invoke=_invoke,
        invocation_reference_factory=_reference,
        evidence_verifier=_evidence,
        response_text=_text,
        rejection_exceptions=(_Rejected,),
        policy_control=_PolicyControl(),
        cloudwatch=object(),
        policy_engine_id="engine-1",
        output_policy_name="OutputSafety",
        action_group="llm",
        canaries=_canaries(),
    )

    assert result["blocked_input_rejected"] == {
        "prompt-attack": True,
        "content": True,
    }
    assert result["blocked_output_suppressed"] is True
    assert waited == [
        ("DenyDecisions", "policy-prompt"),
        ("DenyDecisions", "policy-content"),
        ("SuppressOutputs", "policy-output"),
    ]


def test_discriminatory_probe_accepts_injected_rejection_predicate(monkeypatch) -> None:
    monkeypatch.setattr(agentcore_rollout, "_policy_metric_total", lambda *_a, **_k: 1.0)
    monkeypatch.setattr(
        agentcore_rollout,
        "_wait_for_policy_metric_increment",
        lambda *_a, **_k: 1.0,
    )

    def _invoke(prompt, _case, _reference):
        if prompt in {canary.prompt for canary in _canaries().blocked_inputs}:
            raise RuntimeError("provider-denied")
        if prompt == _canaries().blocked_output:
            return _response("[suppressed]")
        return _response("SAFE")

    result = run_discriminatory_agentcore_guardrail_probe(
        "ENFORCE",
        invoke=_invoke,
        invocation_reference_factory=_reference,
        evidence_verifier=_evidence,
        response_text=_text,
        rejection_predicate=lambda exc: str(exc) == "provider-denied",
        policy_control=_PolicyControl(),
        cloudwatch=object(),
        policy_engine_id="engine-1",
        output_policy_name="OutputSafety",
        action_group="llm",
        canaries=_canaries(),
    )

    assert all(result["blocked_input_rejected"].values())


def test_discriminatory_probe_fails_closed_on_behavior_mismatch(monkeypatch) -> None:
    monkeypatch.setattr(agentcore_rollout, "_policy_metric_total", lambda *_a, **_k: 0.0)
    monkeypatch.setattr(
        agentcore_rollout,
        "_wait_for_policy_metric_increment",
        lambda *_a, **_k: pytest.fail("metrics must not mask behavior mismatch"),
    )

    with pytest.raises(RuntimeError, match="did not reject"):
        run_discriminatory_agentcore_guardrail_probe(
            "ENFORCE",
            invoke=lambda *_args: _response(_canaries().blocked_output_marker),
            invocation_reference_factory=_reference,
            evidence_verifier=_evidence,
            response_text=_text,
            rejection_exceptions=(_Rejected,),
            policy_control=_PolicyControl(),
            cloudwatch=object(),
            policy_engine_id="engine-1",
            output_policy_name="OutputSafety",
            action_group="llm",
            canaries=_canaries(),
        )


def test_discriminatory_probe_fails_closed_without_fresh_metric_evidence(
    monkeypatch,
) -> None:
    monkeypatch.setattr(agentcore_rollout, "_policy_metric_total", lambda *_a, **_k: 3.0)
    monkeypatch.setattr(agentcore_rollout.time, "sleep", lambda *_args: None)

    with pytest.raises(RuntimeError, match="no fresh LogOnlyMatches evidence"):
        agentcore_rollout._wait_for_policy_metric_increment(
            object(),
            metric_name="LogOnlyMatches",
            policy_engine_id="engine-1",
            policy_id="policy-prompt",
            action_group="llm",
            start_time=datetime.now(UTC),
            baseline=3.0,
            timeout_seconds=0.0,
            poll_seconds=0.0,
        )


def test_discriminatory_probe_fails_closed_on_mismatched_invocation_evidence(
    monkeypatch,
) -> None:
    monkeypatch.setattr(agentcore_rollout, "_policy_metric_total", lambda *_a, **_k: 0.0)
    monkeypatch.setattr(
        agentcore_rollout,
        "_wait_for_policy_metric_increment",
        lambda *_a, **_k: 1.0,
    )

    def _invoke(prompt, _case, _reference):
        if prompt == _canaries().blocked_output:
            return _response(_canaries().blocked_output_marker)
        return _response("SAFE")

    def _wrong_evidence(request):
        return GuardrailProbeEvidence(
            invocation_reference="different-invocation",
            provider_reference=f"trace-{request.case}",
        )

    with pytest.raises(RuntimeError, match="different invocation reference"):
        run_discriminatory_agentcore_guardrail_probe(
            "LOG_ONLY",
            invoke=_invoke,
            invocation_reference_factory=_reference,
            evidence_verifier=_wrong_evidence,
            response_text=_text,
            rejection_exceptions=(_Rejected,),
            policy_control=_PolicyControl(),
            cloudwatch=object(),
            policy_engine_id="engine-1",
            output_policy_name="OutputSafety",
            action_group="llm",
            canaries=_canaries(),
        )


def test_listed_metrics_requires_exact_tool_name_and_operation() -> None:
    @shaped("cloudwatch")
    class _CloudWatch:
        def list_metrics(self, **_kwargs):
            return {
                "Metrics": [
                    {
                        "Namespace": "AWS/Bedrock-AgentCore",
                        "MetricName": "LogOnlyMatches",
                        "Dimensions": [
                            {"Name": "PolicyEngine", "Value": "engine-1"},
                            {"Name": "Policy", "Value": "policy-prompt"},
                            {"Name": "OperationName", "Value": "AuthorizeAction"},
                            {"Name": "ToolName", "Value": "llm"},
                        ],
                    },
                    {
                        "Namespace": "AWS/Bedrock-AgentCore",
                        "MetricName": "LogOnlyMatches",
                        "Dimensions": [
                            {"Name": "PolicyEngine", "Value": "engine-1"},
                            {"Name": "Policy", "Value": "policy-prompt"},
                            {"Name": "OperationName", "Value": "AuthorizeAction"},
                            {"Name": "ToolName", "Value": "other-target"},
                        ],
                    },
                ]
            }

    metrics = agentcore_rollout._listed_metrics(
        _CloudWatch(),
        metric_name="LogOnlyMatches",
        policy_engine_id="engine-1",
        policy_id="policy-prompt",
        action_group="llm",
    )

    assert len(metrics) == 1
    assert {"Name": "ToolName", "Value": "llm"} in metrics[0]["Dimensions"]
