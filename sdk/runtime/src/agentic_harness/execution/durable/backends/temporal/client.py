"""Explicit, secure Temporal workflow starter."""

from __future__ import annotations

import asyncio
from datetime import timedelta
from typing import Any

from agentic_harness.execution.durable.backends.temporal.compatibility import (
    workflow_id_policies,
)
from agentic_harness.execution.durable.backends.temporal.connection import (
    connect_kwargs,
    tracing_interceptors,
)
from agentic_harness.execution.durable.backends.temporal.messaging import continuation_memo
from agentic_harness.shared.config import AwsEnvironment, as_region
from agentic_harness.shared.observability import JourneyContinuation


async def start_workflow(
    workflow: str,
    workflow_input: Any,
    *,
    workflow_id: str,
    task_queue: str,
    address: str,
    region: str | AwsEnvironment,
    namespace: str = "default",
    execution_timeout_seconds: float | None = None,
    observability_enabled: bool = True,
    journey_continuation: JourneyContinuation | None = None,
    connect_options: dict | None = None,
    workflow_id_conflict_policy: str = "fail",
    workflow_id_reuse_policy: str = "allow_duplicate_failed_only",
    wait: bool = False,
) -> Any | None:
    """Start with explicit duplicate semantics; optionally await the result."""

    from temporalio.client import Client

    client = await Client.connect(
        address,
        interceptors=tracing_interceptors(enabled=observability_enabled),
        **connect_kwargs(
            as_region(region),
            namespace=namespace,
            **(connect_options or {}),
        ),
    )
    start_kwargs: dict[str, Any] = {
        "id": workflow_id,
        "task_queue": task_queue,
        **workflow_id_policies(
            workflow_id_conflict_policy,
            workflow_id_reuse_policy,
        ),
    }
    if execution_timeout_seconds is not None:
        start_kwargs["execution_timeout"] = timedelta(seconds=execution_timeout_seconds)
    memo = continuation_memo(journey_continuation)
    if memo:
        start_kwargs["memo"] = memo
    handle = await client.start_workflow(
        workflow,
        workflow_input,
        **start_kwargs,
    )
    if wait:
        return await handle.result()
    return None


def start_workflow_sync(*args, **kwargs) -> Any | None:
    return asyncio.run(start_workflow(*args, **kwargs))


__all__ = ["start_workflow", "start_workflow_sync"]
