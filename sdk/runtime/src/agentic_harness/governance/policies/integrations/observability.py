"""Observability integration for privacy-safe policy evidence."""

from agentic_harness.governance.policies.evidence import PolicyEvidence
from agentic_harness.governance.policies.temporal import TemporalEnforcementResult

NATIVE_TEMPORAL_METRIC_NAMESPACE = "AWS/Bedrock-AgentCore"
NATIVE_TEMPORAL_METRIC_NAME = "TemporalLatency"
NATIVE_TEMPORAL_SPAN_ATTRIBUTES = frozenset(
    {
        "aws.agentcore.policy.temporal.latency_ms",
        "aws.agentcore.policy.temporal.evaluation_invoked",
        "aws.agentcore.policy.temporal.event_timestamp_ns",
    }
)


def policy_result_attributes(result: TemporalEnforcementResult) -> dict[str, str | bool | int]:
    """Return bounded, low-cardinality policy attributes for logs/spans."""

    attributes: dict[str, str | bool | int] = {
        "policy_ref": result.policy_ref,
        "action": result.action,
        "outcome": "allowed" if result.decision.allowed else "denied",
        "reason_code": result.decision.reason.split(":", 1)[0],
        "enforced": result.enforced,
    }
    if result.prerequisite_age_seconds is not None:
        attributes["prerequisite_age_seconds"] = result.prerequisite_age_seconds
    return attributes


__all__ = [
    "NATIVE_TEMPORAL_METRIC_NAME",
    "NATIVE_TEMPORAL_METRIC_NAMESPACE",
    "NATIVE_TEMPORAL_SPAN_ATTRIBUTES",
    "PolicyEvidence",
    "policy_result_attributes",
]
