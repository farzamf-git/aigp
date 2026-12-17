"""Lazy AgentCore host wrapper for injected business and control handlers."""

from __future__ import annotations

import asyncio
import inspect
from collections.abc import Callable, Sequence
from contextlib import asynccontextmanager
from typing import Any

from agentic_harness.execution.runtime.agentcore.context.propagation import (
    normalize_request_context,
)
from agentic_harness.execution.runtime.agentcore.errors import RuntimeHostError
from agentic_harness.execution.runtime.agentcore.hosting.async_tasks import NativeAsyncTaskManager
from agentic_harness.execution.runtime.agentcore.hosting.controls import RuntimeControl
from agentic_harness.shared.contracts.execution import RuntimeInvocation, RuntimeProtocol
from agentic_harness.shared.contracts.execution.ports import (
    ContextIdentityEvidenceResolver,
    ContextIdentityResolver,
    ContextJourneyResolver,
    LifecycleHook,
    RuntimeEvidenceEmitter,
    RuntimeHandler,
)


async def _maybe_await(value: Any) -> Any:
    if inspect.isawaitable(value):
        return await value
    return value


class AgentCoreRuntimeHost:
    """Adapt one generic handler to ``BedrockAgentCoreApp`` lazily.

    The wrapper owns no agent registry, gateway routing, identity policy,
    telemetry provider, deployment lifecycle, or durable retry behavior.
    """

    def __init__(
        self,
        handler: RuntimeHandler,
        *,
        protocol: RuntimeProtocol = RuntimeProtocol.HTTP,
        identity_resolver: ContextIdentityResolver | None = None,
        identity_evidence_resolver: ContextIdentityEvidenceResolver | None = None,
        journey_resolver: ContextJourneyResolver | None = None,
        evidence_emitter: RuntimeEvidenceEmitter | None = None,
        controls: Sequence[RuntimeControl] = (),
        startup: LifecycleHook | None = None,
        shutdown: LifecycleHook | None = None,
        app_factory: Callable[..., Any] | None = None,
        debug: bool = False,
    ) -> None:
        self._handler = handler
        self._protocol = protocol
        self._identity_resolver = identity_resolver
        self._identity_evidence_resolver = identity_evidence_resolver
        self._journey_resolver = journey_resolver
        self._evidence_emitter = evidence_emitter
        self._controls = tuple(controls)
        control_names = [control.name for control in self._controls]
        if len(control_names) != len(set(control_names)):
            raise ValueError("runtime control names must be unique")
        self._startup = startup
        self._shutdown = shutdown
        self._app_factory = app_factory
        self._debug = debug
        self._app: Any = None
        self._async_tasks: NativeAsyncTaskManager | None = None

    @property
    def is_built(self) -> bool:
        """Whether the optional AgentCore application has been constructed."""

        return self._app is not None

    @property
    def async_tasks(self) -> NativeAsyncTaskManager:
        """Return native task tracking after the AgentCore app is built."""

        if self._async_tasks is None:
            raise RuntimeHostError("build the AgentCore application before starting async tasks")
        return self._async_tasks

    async def handle(self, payload: Any, context: Any = None) -> Any:
        """Normalize one inbound request and invoke the injected handler."""

        request_context = normalize_request_context(
            context,
            identity_resolver=self._identity_resolver,
            identity_evidence_resolver=self._identity_evidence_resolver,
            journey_resolver=self._journey_resolver,
        )
        for control in self._controls:
            try:
                matched = control.matches(payload)
            except Exception as exc:
                raise RuntimeHostError(
                    f"runtime control {control.name!r} could not classify the request"
                ) from exc
            if not matched:
                continue
            self._emit_evidence(
                "runtime.control.accepted",
                request_context,
                {"control.name": control.name},
            )
            try:
                result = await _maybe_await(control.handle(payload, request_context))
            except asyncio.CancelledError:
                self._emit_evidence(
                    "runtime.control.cancelled",
                    request_context,
                    {"control.name": control.name},
                )
                raise
            except Exception as exc:
                self._emit_evidence(
                    "runtime.control.failed",
                    request_context,
                    {
                        "control.name": control.name,
                        "error.type": type(exc).__name__,
                    },
                )
                raise
            self._emit_evidence(
                "runtime.control.completed",
                request_context,
                {"control.name": control.name},
            )
            return result

        invocation = RuntimeInvocation(
            payload=payload,
            protocol=self._protocol,
            trace=request_context.trace,
            journey_id=request_context.journey_id,
            application_job_id=request_context.application_job_id,
        )
        self._emit_evidence("runtime.request.accepted", request_context)
        try:
            result = await _maybe_await(self._handler(invocation, request_context))
        except asyncio.CancelledError:
            self._emit_evidence("runtime.request.cancelled", request_context)
            raise
        except Exception as exc:
            self._emit_evidence(
                "runtime.request.failed",
                request_context,
                {"error.type": type(exc).__name__},
            )
            raise
        self._emit_evidence("runtime.request.completed", request_context)
        return result

    def _emit_evidence(
        self,
        event: str,
        context: Any,
        attributes: dict[str, Any] | None = None,
    ) -> None:
        """Emit bounded lifecycle evidence without coupling Runtime to a backend."""

        if self._evidence_emitter is None:
            return
        try:
            self._evidence_emitter(event, context, dict(attributes or {}))
        except Exception:
            return

    def handle_sync(self, payload: Any, context: Any = None) -> Any:
        """Invoke the host from synchronous code when no event loop is active."""

        try:
            asyncio.get_running_loop()
        except RuntimeError:
            return asyncio.run(self.handle(payload, context))
        raise RuntimeHostError("handle_sync cannot run inside an active event loop; await handle")

    def build_app(self) -> Any:
        """Build and memoize ``BedrockAgentCoreApp`` without import-time SDK use."""

        if self._app is not None:
            return self._app

        factory = self._app_factory
        if factory is None:
            try:
                from bedrock_agentcore import BedrockAgentCoreApp
            except ImportError as exc:
                raise RuntimeHostError(
                    "bedrock-agentcore is required to build an AgentCore host"
                ) from exc
            factory = BedrockAgentCoreApp

        @asynccontextmanager
        async def lifespan(app: Any):
            del app
            if self._startup is not None:
                await _maybe_await(self._startup())
            try:
                yield
            finally:
                if self._shutdown is not None:
                    await _maybe_await(self._shutdown())

        try:
            app = factory(debug=self._debug, lifespan=lifespan)
        except TypeError:
            app = factory()

        async def entrypoint(payload: Any, context: Any = None) -> Any:
            return await self.handle(payload, context)

        async_task = getattr(app, "async_task", None)
        registered_entrypoint = async_task(entrypoint) if callable(async_task) else entrypoint
        app.entrypoint(registered_entrypoint)

        self._app = app
        self._async_tasks = NativeAsyncTaskManager(
            app,
            evidence_emitter=lambda event, attributes: self._emit_evidence(
                event,
                None,
                dict(attributes),
            ),
        )
        return app

    def run(self, *, port: int = 8080, host: str | None = None, **kwargs: Any) -> None:
        """Run the lazily built AgentCore application."""

        self.build_app().run(port=port, host=host, **kwargs)
