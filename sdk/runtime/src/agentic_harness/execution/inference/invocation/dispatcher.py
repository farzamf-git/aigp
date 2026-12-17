"""Dispatch an invocation to the adapter for its already-selected endpoint."""

from __future__ import annotations

from collections.abc import Mapping

from agentic_harness.shared.contracts.inference import (
    InferenceEndpoint,
    InferenceInvocation,
    InferenceInvoker,
    InferenceResponse,
)


class InferenceDispatcher:
    """Endpoint dispatcher with no routing, retries, or fallback."""

    def __init__(self, invokers: Mapping[InferenceEndpoint, InferenceInvoker]) -> None:
        self._invokers = dict(invokers)

    def invoke(self, invocation: InferenceInvocation) -> InferenceResponse:
        invoker = self._invokers.get(invocation.target.endpoint)
        if invoker is None:
            raise ValueError(
                f"no invoker registered for endpoint {invocation.target.endpoint.value!r}"
            )
        return invoker.invoke(invocation)


__all__ = ["InferenceDispatcher"]
