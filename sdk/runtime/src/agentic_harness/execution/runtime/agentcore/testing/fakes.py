"""Deterministic AgentCore Runtime fakes for unit and contract tests."""

from __future__ import annotations

from collections.abc import Callable
from typing import Any

from agentic_harness.shared.contracts.execution import RuntimeInvocation, RuntimeResponse


class RecordingRuntimeInvoker:
    """Queue normalized responses and record every invocation."""

    def __init__(self, responses: list[RuntimeResponse]) -> None:
        self.responses = list(responses)
        self.invocations: list[RuntimeInvocation] = []

    def invoke(self, invocation: RuntimeInvocation) -> RuntimeResponse:
        self.invocations.append(invocation)
        if not self.responses:
            raise AssertionError("RecordingRuntimeInvoker has no queued response")
        return self.responses.pop(0)

    async def ainvoke(self, invocation: RuntimeInvocation) -> RuntimeResponse:
        return self.invoke(invocation)


class FakeStreamingBody:
    """Streaming-body double that records closure."""

    def __init__(self, body: bytes) -> None:
        self.body = body
        self.closed = False
        self.read_sizes: list[int | None] = []

    def read(self, amount: int | None = None) -> bytes:
        self.read_sizes.append(amount)
        if amount is None:
            return self.body
        return self.body[:amount]

    def close(self) -> None:
        self.closed = True


class FakeAgentCoreDataClient:
    """Record direct data-plane calls and return queued dictionaries."""

    def __init__(
        self,
        responses: list[dict[str, Any]] | None = None,
        *,
        error: Exception | None = None,
    ) -> None:
        self.responses = list(responses or [])
        self.error = error
        self.invocations: list[dict[str, Any]] = []
        self.stops: list[dict[str, Any]] = []

    def invoke_agent_runtime(self, **kwargs: Any) -> dict[str, Any]:
        self.invocations.append(dict(kwargs))
        if self.error is not None:
            raise self.error
        if not self.responses:
            raise AssertionError("FakeAgentCoreDataClient has no queued response")
        return self.responses.pop(0)

    def stop_runtime_session(self, **kwargs: Any) -> dict[str, Any]:
        self.stops.append(dict(kwargs))
        return {"statusCode": 200}


class FakeAgentCoreApp:
    """Minimal ``BedrockAgentCoreApp`` double."""

    def __init__(self, **kwargs: Any) -> None:
        self.kwargs = dict(kwargs)
        self.handler: Callable[..., Any] | None = None
        self.async_task_handlers: list[Callable[..., Any]] = []
        self.run_calls: list[dict[str, Any]] = []
        self.native_async_tasks: dict[int, dict[str, Any]] = {}
        self._next_task_id = 1

    def entrypoint(self, handler: Callable[..., Any]) -> Callable[..., Any]:
        self.handler = handler
        return handler

    def async_task(self, handler: Callable[..., Any]) -> Callable[..., Any]:
        """Mirror SDK registration so host tests prove native busy tracking."""

        self.async_task_handlers.append(handler)
        return handler

    def add_async_task(self, name: str, metadata: dict | None = None) -> int:
        task_id = self._next_task_id
        self._next_task_id += 1
        self.native_async_tasks[task_id] = {
            "name": name,
            "metadata": dict(metadata or {}),
            "complete": False,
        }
        return task_id

    def complete_async_task(self, task_id: int) -> bool:
        task = self.native_async_tasks.get(task_id)
        if task is None or task["complete"]:
            return False
        task["complete"] = True
        return True

    def run(self, *, port: int, host: str | None = None, **kwargs: Any) -> None:
        self.run_calls.append({"port": port, "host": host, **kwargs})
