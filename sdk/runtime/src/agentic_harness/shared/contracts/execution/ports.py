"""Dependency-inversion seams for execution hosts and clients."""

from __future__ import annotations

from collections.abc import Awaitable, Callable, Mapping
from typing import Any, Protocol, runtime_checkable

from agentic_harness.shared.contracts.execution.models import (
    RuntimeHostTarget,
    RuntimeInvocation,
    RuntimeRequestContext,
    RuntimeResponse,
)

RuntimeHandlerResult = Any | Awaitable[Any]
RuntimeHandler = Callable[[RuntimeInvocation, RuntimeRequestContext], RuntimeHandlerResult]
RuntimeHealthHandler = Callable[[Any], RuntimeHandlerResult]
RuntimeControlMatcher = Callable[[Any], bool]
RuntimeControlHandler = Callable[[Any, RuntimeRequestContext], RuntimeHandlerResult]
ContextIdentityResolver = Callable[[Mapping[str, str], Any], Any]
ContextIdentityEvidenceResolver = Callable[[Any, Mapping[str, str], Any], Any]
ContextJourneyResolver = Callable[[str | None, Mapping[str, str], Any], Any]
RuntimeEvidenceEmitter = Callable[
    [str, RuntimeRequestContext, Mapping[str, Any]],
    None,
]
PropagationInjector = Callable[[], Mapping[str, str]]
LifecycleHook = Callable[[], None | Awaitable[None]]


@runtime_checkable
class RuntimeInvoker(Protocol):
    """Invoke a concrete execution target without discovering it."""

    def invoke(self, invocation: RuntimeInvocation) -> RuntimeResponse: ...

    async def ainvoke(self, invocation: RuntimeInvocation) -> RuntimeResponse: ...


@runtime_checkable
class RuntimeHostAdapter(Protocol):
    """Invoke one concrete execution substrate selected by ``RuntimeHostTarget``."""

    def invoke(
        self,
        target: RuntimeHostTarget,
        invocation: RuntimeInvocation,
    ) -> RuntimeResponse: ...

    async def ainvoke(
        self,
        target: RuntimeHostTarget,
        invocation: RuntimeInvocation,
    ) -> RuntimeResponse: ...
