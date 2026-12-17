"""Structural ports for model inference."""

from __future__ import annotations

from collections.abc import Iterable
from typing import Protocol

from agentic_harness.shared.contracts.inference.models import (
    InferenceInvocation,
    InferenceResponse,
    InferenceStreamEvent,
)


class InferenceInvoker(Protocol):
    """Invoke exactly the target carried by the invocation."""

    def invoke(self, invocation: InferenceInvocation) -> InferenceResponse: ...


class StreamingInferenceInvoker(Protocol):
    """Stream exactly the target carried by the invocation."""

    def stream(self, invocation: InferenceInvocation) -> Iterable[InferenceStreamEvent]: ...


__all__ = ["InferenceInvoker", "StreamingInferenceInvoker"]
