"""Generic AgentCore reserved endpoint for a single orchestration step."""

from __future__ import annotations

import inspect
from collections.abc import Awaitable, Callable, Mapping
from typing import Any

from agentic_harness.execution.runtime.agentcore.hosting.controls import RuntimeControl
from agentic_harness.execution.runtime.agentcore.orchestration.models import (
    ExecuteOrchestrationStepCommand,
    OrchestrationStepResult,
)
from agentic_harness.shared.contracts.execution import RuntimeRequestContext

STEP_COMMAND_KEY = "_agentic_orchestration_step"
STEP_RESULT_KEY = "_agentic_orchestration_step_result"

StepAuthorizer = Callable[
    [ExecuteOrchestrationStepCommand, RuntimeRequestContext],
    None | Awaitable[None],
]
StepHandler = Callable[
    [ExecuteOrchestrationStepCommand, RuntimeRequestContext],
    OrchestrationStepResult | Awaitable[OrchestrationStepResult],
]


async def _maybe_await(value: Any) -> Any:
    if inspect.isawaitable(value):
        return await value
    return value


def orchestration_step_control(
    *,
    authorize: StepAuthorizer,
    execute: StepHandler,
) -> RuntimeControl:
    """Return a fail-closed Runtime control for one governed step.

    Authorization is mandatory and always runs before the application handler,
    including when the handler elects to reuse a completed result.
    """

    def matches(payload: Any) -> bool:
        return isinstance(payload, Mapping) and STEP_COMMAND_KEY in payload

    async def handle(payload: Any, context: RuntimeRequestContext) -> dict[str, Any]:
        if not isinstance(payload, Mapping) or set(payload) != {STEP_COMMAND_KEY}:
            raise ValueError("invalid orchestration-step envelope")
        command = ExecuteOrchestrationStepCommand.model_validate(payload[STEP_COMMAND_KEY])
        await _maybe_await(authorize(command, context))
        result = OrchestrationStepResult.model_validate(
            await _maybe_await(execute(command, context))
        )
        if (
            result.execution_ref != command.execution_ref
            or result.application_ref != command.application_ref
            or result.step_id != command.step_id
            or result.attempt != command.attempt
            or result.authority_version != command.authority_version
        ):
            raise ValueError("orchestration-step result does not match its command")
        return {STEP_RESULT_KEY: result.model_dump(mode="json")}

    return RuntimeControl(
        name="orchestration-step",
        matches=matches,
        handle=handle,
    )


def step_command_payload(command: ExecuteOrchestrationStepCommand) -> dict[str, Any]:
    """Serialize one command as the reserved Runtime request envelope."""

    return {STEP_COMMAND_KEY: command.model_dump(mode="json")}


def step_result_from_payload(payload: Any) -> OrchestrationStepResult:
    """Validate one reserved Runtime response envelope."""

    if not isinstance(payload, Mapping) or set(payload) != {STEP_RESULT_KEY}:
        raise ValueError("invalid orchestration-step result envelope")
    return OrchestrationStepResult.model_validate(payload[STEP_RESULT_KEY])


__all__ = [
    "STEP_COMMAND_KEY",
    "STEP_RESULT_KEY",
    "StepAuthorizer",
    "StepHandler",
    "orchestration_step_control",
    "step_command_payload",
    "step_result_from_payload",
]
