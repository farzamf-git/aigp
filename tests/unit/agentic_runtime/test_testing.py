from __future__ import annotations

import pytest

from agentic_harness.execution.runtime.agentcore import RuntimeInvocation, RuntimeResponse
from agentic_harness.execution.runtime.agentcore.testing import RecordingRuntimeInvoker


@pytest.mark.asyncio
async def test_recording_invoker_supports_sync_and_async_calls() -> None:
    fake = RecordingRuntimeInvoker(
        [
            RuntimeResponse(body=b"one", content_type="text/plain"),
            RuntimeResponse(body=b"two", content_type="text/plain"),
        ]
    )
    first = RuntimeInvocation(payload="first")
    second = RuntimeInvocation(payload="second")
    assert fake.invoke(first).text == "one"
    assert (await fake.ainvoke(second)).text == "two"
    assert fake.invocations == [first, second]
