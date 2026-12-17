"""Native AgentCore asynchronous-task lifecycle with privacy-safe evidence."""

from __future__ import annotations

from collections.abc import Callable, Mapping
from dataclasses import dataclass
from typing import Any

from agentic_harness.execution.runtime.agentcore.errors import RuntimeHostError

AsyncTaskEvidenceEmitter = Callable[[str, Mapping[str, Any]], None]


@dataclass(frozen=True, slots=True)
class NativeAsyncTaskRef:
    """Opaque reference to a task tracked by the AgentCore host process."""

    task_id: int
    name: str


class NativeAsyncTaskManager:
    """Adapt ``BedrockAgentCoreApp`` task APIs without owning durable workflow state.

    Native task tracking keeps the Runtime lifecycle busy while bounded
    background work is active. Temporal or another Durable backend remains the
    authority for retries, checkpoints, replay, timers, and compensation.
    """

    def __init__(
        self,
        app: Any,
        *,
        evidence_emitter: AsyncTaskEvidenceEmitter | None = None,
    ) -> None:
        self._app = app
        self._evidence_emitter = evidence_emitter

    def start(
        self,
        name: str,
        *,
        metadata: Mapping[str, str | int | float | bool] | None = None,
    ) -> NativeAsyncTaskRef:
        normalized = name.strip()
        if not normalized or len(normalized) > 128:
            raise ValueError("native async task name must contain 1-128 characters")
        add = getattr(self._app, "add_async_task", None)
        if not callable(add):
            raise RuntimeHostError("installed AgentCore SDK does not support add_async_task")
        safe_metadata = dict(metadata or {})
        if len(safe_metadata) > 16:
            raise ValueError("native async task metadata is limited to 16 content-free fields")
        task_id = add(normalized, metadata=safe_metadata or None)
        if not isinstance(task_id, int) or task_id < 0:
            raise RuntimeHostError("AgentCore returned an invalid asynchronous task identifier")
        self._emit(
            "runtime.async_task.started",
            {"task.name": normalized, "task.id": task_id},
        )
        return NativeAsyncTaskRef(task_id=task_id, name=normalized)

    def complete(self, task: NativeAsyncTaskRef) -> None:
        complete = getattr(self._app, "complete_async_task", None)
        if not callable(complete):
            raise RuntimeHostError("installed AgentCore SDK does not support complete_async_task")
        if complete(task.task_id) is not True:
            raise RuntimeHostError("AgentCore did not acknowledge asynchronous task completion")
        self._emit(
            "runtime.async_task.completed",
            {"task.name": task.name, "task.id": task.task_id},
        )

    def _emit(self, event: str, attributes: Mapping[str, Any]) -> None:
        if self._evidence_emitter is None:
            return
        try:
            self._evidence_emitter(event, attributes)
        except Exception:
            return
