"""Exact managed-subject verification for AgentCore evaluation evidence."""

from __future__ import annotations

from typing import Any

from agentic_harness.governance.evaluation.contracts.models import (
    EvaluationSubjectKind,
    EvaluationSubjectRef,
)
from agentic_harness.governance.evaluation.providers.errors import EvaluationProviderResultInvalid


def verify_agentcore_harness_subject(
    subject: EvaluationSubjectRef,
    *,
    adapter: Any,
    require_tool_free: bool = False,
) -> str | None:
    """Verify an immutable Harness version and named endpoint before evaluation.

    This verifier reads but never creates, updates, invokes, or deletes the Harness.
    """

    if subject.kind is not EvaluationSubjectKind.AGENTCORE_HARNESS:
        return None
    harness_id = subject.resource_arn.rsplit("/", 1)[-1]
    harness_response = adapter.get_harness(
        {"harnessId": harness_id, "harnessVersion": subject.version}
    )
    harness = harness_response.get("harness") or {}
    if (
        harness.get("harnessId") != harness_id
        or harness.get("arn") != subject.resource_arn
        or str(harness.get("status", "")).upper() != "READY"
    ):
        raise EvaluationProviderResultInvalid(
            "AgentCore Harness version is absent, mismatched, or not ready"
        )
    if require_tool_free and (
        tuple(harness.get("tools") or ()) or tuple(harness.get("allowedTools") or ())
    ):
        raise EvaluationProviderResultInvalid(
            "release certification requires a dedicated tool-free AgentCore Harness"
        )

    endpoint_response = adapter.get_harness_endpoint(
        {"harnessId": harness_id, "endpointName": subject.endpoint_name}
    )
    endpoint = endpoint_response.get("endpoint") or {}
    if (
        endpoint.get("harnessId") != harness_id
        or endpoint.get("endpointName") != subject.endpoint_name
        or endpoint.get("arn") != subject.endpoint_arn
        or str(endpoint.get("status", "")).upper() != "READY"
        or str(endpoint.get("liveVersion", "")) != subject.version
        or str(endpoint.get("targetVersion", "")) != subject.version
    ):
        raise EvaluationProviderResultInvalid(
            "AgentCore Harness endpoint is not ready and pinned to the exact version"
        )
    harness_name = str(harness.get("harnessName") or "")
    if not harness_name:
        raise EvaluationProviderResultInvalid("AgentCore Harness response omitted its stable name")
    return f"{harness_name}.{subject.endpoint_name}"


__all__ = ["verify_agentcore_harness_subject"]
