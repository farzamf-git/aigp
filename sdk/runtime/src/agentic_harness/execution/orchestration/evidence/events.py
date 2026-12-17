"""Best-effort content-free event emission."""

from __future__ import annotations

import contextlib
from typing import Any, Protocol, runtime_checkable

from agentic_harness.execution.orchestration.definitions import StepExecutionContext


@runtime_checkable
class OrchestrationEventHook(Protocol):
    def __call__(self, event: str, **fields: Any) -> None: ...


def noop_event(_event: str, **_fields: Any) -> None:
    return None


def emit(
    hook: OrchestrationEventHook,
    event: str,
    context: StepExecutionContext | None,
    **fields: Any,
) -> None:
    """Emit bounded evidence; telemetry failure cannot alter execution."""

    with contextlib.suppress(Exception):
        evidence = context.as_event_attributes() if context is not None else {}
        hook(event, **fields, **evidence)
