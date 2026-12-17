"""Deterministic inference test doubles."""

from __future__ import annotations

from agentic_harness.execution.inference.invocation.usage import usage_of
from agentic_harness.shared.contracts.inference import InferenceInvocation, InferenceResponse


class RecordingInferenceInvoker:
    """Record invocations and return a configured response."""

    def __init__(self, response: dict | None = None) -> None:
        self.response = response or {"usage": {}}
        self.invocations: list[InferenceInvocation] = []

    def invoke(self, invocation: InferenceInvocation) -> InferenceResponse:
        self.invocations.append(invocation)
        return InferenceResponse(
            target=invocation.target,
            output=self.response,
            usage=usage_of(self.response),
        )


__all__ = ["RecordingInferenceInvoker"]
