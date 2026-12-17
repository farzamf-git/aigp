from __future__ import annotations

import inspect

import pytest

from agentic_harness.execution.runtime.agentcore import (
    AgentCoreRuntimeHost,
    RuntimeControl,
    RuntimeHostError,
)
from agentic_harness.execution.runtime.agentcore.integrations.health import health_control
from agentic_harness.execution.runtime.agentcore.testing import FakeAgentCoreApp


@pytest.mark.asyncio
async def test_host_is_lazy_and_adapts_sync_handler() -> None:
    apps = []

    def factory(**kwargs):
        app = FakeAgentCoreApp(**kwargs)
        apps.append(app)
        return app

    def handler(invocation, context):
        return {"payload": invocation.payload, "session": context.session_id}

    host = AgentCoreRuntimeHost(handler, app_factory=factory)
    assert host.is_built is False
    app = host.build_app()
    assert host.build_app() is app
    assert len(apps) == 1
    assert app.async_task_handlers == [app.handler]
    result = await app.handler(
        {"message": "hello"},
        {"session_id": "session-" + "x" * 40},
    )
    assert result == {
        "payload": {"message": "hello"},
        "session": "session-" + "x" * 40,
    }


@pytest.mark.asyncio
async def test_host_adapts_async_handler_and_lifecycle() -> None:
    events = []

    async def handler(invocation, context):
        return invocation.payload

    async def startup():
        events.append("start")

    async def shutdown():
        events.append("stop")

    host = AgentCoreRuntimeHost(
        handler,
        startup=startup,
        shutdown=shutdown,
        app_factory=FakeAgentCoreApp,
    )
    app = host.build_app()
    async with app.kwargs["lifespan"](app):
        assert events == ["start"]
    assert events == ["start", "stop"]


def test_native_async_task_lifecycle_uses_agentcore_tracking() -> None:
    evidence = []
    host = AgentCoreRuntimeHost(
        lambda invocation, context: invocation.payload,
        app_factory=FakeAgentCoreApp,
        evidence_emitter=lambda event, context, attributes: evidence.append((event, attributes)),
    )
    app = host.build_app()

    task = host.async_tasks.start("document-extraction", metadata={"step": "extract"})
    host.async_tasks.complete(task)

    assert app.native_async_tasks[task.task_id]["complete"] is True
    assert [event for event, _ in evidence] == [
        "runtime.async_task.started",
        "runtime.async_task.completed",
    ]


@pytest.mark.asyncio
async def test_handle_sync_rejects_active_event_loop() -> None:
    host = AgentCoreRuntimeHost(lambda invocation, context: invocation.payload)
    with pytest.raises(RuntimeHostError, match="active event loop"):
        host.handle_sync({"message": "hello"})


@pytest.mark.asyncio
async def test_reserved_health_contract_bypasses_business_handler() -> None:
    business_calls = []
    health_calls = []

    def business(invocation, context):
        business_calls.append((invocation, context))
        return {"wrong": True}

    def health(context):
        health_calls.append(context)
        return {"contract": "agentic.health.check@v1", "alive": True, "ready": True}

    host = AgentCoreRuntimeHost(business, controls=(health_control(health),))
    result = await host.handle({"_agentic_health": {"version": "v1", "mode": "readiness"}})
    assert result["contract"] == "agentic.health.check@v1"
    assert business_calls == []
    assert len(health_calls) == 1


@pytest.mark.asyncio
async def test_runtime_control_matcher_failure_is_sanitized_and_fails_closed() -> None:
    def broken_matcher(_payload):
        raise ValueError("sensitive classifier detail")

    host = AgentCoreRuntimeHost(
        lambda invocation, context: invocation.payload,
        controls=(
            RuntimeControl(
                name="broken",
                matches=broken_matcher,
                handle=lambda payload, context: payload,
            ),
        ),
    )
    with pytest.raises(RuntimeHostError, match="could not classify"):
        await host.handle({"reserved": True})


@pytest.mark.asyncio
async def test_unconfigured_health_payload_is_ordinary_business_input() -> None:
    host = AgentCoreRuntimeHost(lambda invocation, context: invocation.payload)

    payload = {"_agentic_health": {"version": "v1"}}

    assert await host.handle(payload) == payload


def test_duplicate_runtime_control_names_are_rejected() -> None:
    control = RuntimeControl(
        name="health",
        matches=lambda payload: False,
        handle=lambda payload, context: payload,
    )

    with pytest.raises(ValueError, match="must be unique"):
        AgentCoreRuntimeHost(
            lambda invocation, context: invocation.payload,
            controls=(control, control),
        )


def test_installed_agentcore_host_contract() -> None:
    sdk = pytest.importorskip("bedrock_agentcore")
    context_module = pytest.importorskip("bedrock_agentcore.runtime.context")
    app_parameters = inspect.signature(sdk.BedrockAgentCoreApp).parameters
    context_parameters = inspect.signature(context_module.RequestContext).parameters

    assert {"debug", "lifespan"}.issubset(app_parameters)
    assert {"session_id", "request_headers", "request"}.issubset(context_parameters)
