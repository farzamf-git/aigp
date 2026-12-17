"""Optional adapter from Health Harness probes to AgentCore controls."""

from __future__ import annotations

from typing import Any

from agentic_harness.execution.runtime.agentcore.hosting.controls import RuntimeControl


def health_control(responder: Any) -> RuntimeControl:
    """Adapt an ``agentic-health`` responder without a hard package dependency."""

    def matches(payload: Any) -> bool:
        try:
            from agentic_harness.governance.health import HealthCheckRequest
        except ImportError as exc:
            raise RuntimeError(
                "agentic-health is required when the health Runtime control is configured"
            ) from exc
        return HealthCheckRequest.from_payload(payload) is not None

    def handle(_payload: Any, context: Any) -> Any:
        return responder(context)

    return RuntimeControl(name="health", matches=matches, handle=handle)


__all__ = ["health_control"]
