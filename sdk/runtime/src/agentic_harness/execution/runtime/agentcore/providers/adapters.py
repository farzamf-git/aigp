"""Provider-neutral dispatch adapters for already-selected runtime hosts."""

from __future__ import annotations

import inspect
import json
from collections.abc import Awaitable, Callable, Mapping
from typing import Any

from agentic_harness.shared.contracts.execution import (
    RuntimeHostAdapter,
    RuntimeHostKind,
    RuntimeHostTarget,
    RuntimeInvocation,
    RuntimeResponse,
)

AdapterCall = Callable[
    [RuntimeHostTarget, RuntimeInvocation], RuntimeResponse | Awaitable[RuntimeResponse]
]
LambdaInvoke = Callable[..., Mapping[str, Any]]
HttpInvoke = Callable[[str, bytes, Mapping[str, str]], RuntimeResponse | Awaitable[RuntimeResponse]]
LocalInvoke = Callable[[RuntimeInvocation], RuntimeResponse | Awaitable[RuntimeResponse]]
RuntimeDispatchAuthority = Callable[[RuntimeHostTarget, RuntimeInvocation], None]
RuntimeDispatchEvidence = Callable[[str, Mapping[str, str]], None]


async def _await_if_needed(value: Any) -> Any:
    return await value if inspect.isawaitable(value) else value


class RuntimeHostDispatcher:
    """Dispatch to a provider adapter without performing discovery or routing."""

    def __init__(
        self,
        adapters: Mapping[RuntimeHostKind, RuntimeHostAdapter],
        *,
        authority: RuntimeDispatchAuthority | None = None,
        evidence: RuntimeDispatchEvidence | None = None,
    ) -> None:
        self._adapters = dict(adapters)
        self._authority = authority
        self._evidence = evidence
        if not self._adapters:
            raise ValueError("at least one runtime host adapter is required")

    def invoke(self, target: RuntimeHostTarget, invocation: RuntimeInvocation) -> RuntimeResponse:
        self._before(target, invocation)
        try:
            adapter = self._adapters[target.kind]
        except KeyError as exc:
            raise LookupError(f"no runtime adapter is registered for {target.kind.value}") from exc
        result = adapter.invoke(target, invocation)
        self._after(target, result)
        return result

    async def ainvoke(
        self,
        target: RuntimeHostTarget,
        invocation: RuntimeInvocation,
    ) -> RuntimeResponse:
        self._before(target, invocation)
        try:
            adapter = self._adapters[target.kind]
        except KeyError as exc:
            raise LookupError(f"no runtime adapter is registered for {target.kind.value}") from exc
        result = await adapter.ainvoke(target, invocation)
        self._after(target, result)
        return result

    def _before(self, target: RuntimeHostTarget, invocation: RuntimeInvocation) -> None:
        if self._authority is not None:
            self._authority(target, invocation)
        self._emit(
            "runtime.dispatch.accepted",
            {
                "runtime.host": target.kind.value,
                "runtime.target": target.name,
                "runtime.protocol": target.protocol.value,
            },
        )

    def _after(self, target: RuntimeHostTarget, response: RuntimeResponse) -> None:
        self._emit(
            "runtime.dispatch.completed",
            {
                "runtime.host": target.kind.value,
                "runtime.target": target.name,
                "runtime.status_class": f"{response.status_code // 100}xx",
            },
        )

    def _emit(self, event: str, attributes: Mapping[str, str]) -> None:
        if self._evidence is None:
            return
        try:
            self._evidence(event, attributes)
        except Exception:
            return


class AgentCoreHostAdapter:
    """Bind the existing direct AgentCore invoker to the common host contract."""

    def __init__(self, invoker: Any) -> None:
        self._invoker = invoker

    @staticmethod
    def _bound(target: RuntimeHostTarget, invocation: RuntimeInvocation) -> RuntimeInvocation:
        if target.kind is not RuntimeHostKind.AGENTCORE or target.runtime is None:
            raise ValueError("AgentCore adapter requires an AgentCore runtime target")
        return invocation.model_copy(
            update={"runtime": target.runtime, "protocol": target.protocol}
        )

    def invoke(self, target: RuntimeHostTarget, invocation: RuntimeInvocation) -> RuntimeResponse:
        return self._invoker.invoke(self._bound(target, invocation))

    async def ainvoke(
        self,
        target: RuntimeHostTarget,
        invocation: RuntimeInvocation,
    ) -> RuntimeResponse:
        return await self._invoker.ainvoke(self._bound(target, invocation))


class LambdaHostAdapter:
    """Invoke an injected Lambda client; production traffic should still use Gateway."""

    def __init__(self, invoke: LambdaInvoke) -> None:
        self._invoke = invoke

    def invoke(self, target: RuntimeHostTarget, invocation: RuntimeInvocation) -> RuntimeResponse:
        if target.kind is not RuntimeHostKind.LAMBDA or target.function_arn is None:
            raise ValueError("Lambda adapter requires a Lambda runtime target")
        response = self._invoke(
            FunctionName=target.function_arn,
            InvocationType="RequestResponse",
            Payload=invocation.payload_bytes(),
        )
        payload = response.get("Payload", b"")
        if hasattr(payload, "read"):
            payload = payload.read()
        body = payload if isinstance(payload, bytes) else json.dumps(payload).encode("utf-8")
        return RuntimeResponse(
            body=body,
            content_type="application/json",
            status_code=200 if not response.get("FunctionError") else 502,
            request_id=str(response.get("ResponseMetadata", {}).get("RequestId") or "") or None,
        )

    async def ainvoke(
        self,
        target: RuntimeHostTarget,
        invocation: RuntimeInvocation,
    ) -> RuntimeResponse:
        return self.invoke(target, invocation)


class HttpContainerHostAdapter:
    """Invoke an injected HTTPS transport for EKS/ECS or other container hosts."""

    def __init__(self, invoke: HttpInvoke) -> None:
        self._invoke = invoke

    def invoke(self, target: RuntimeHostTarget, invocation: RuntimeInvocation) -> RuntimeResponse:
        result = self._invoke(
            self._endpoint(target),
            invocation.payload_bytes(),
            {
                "content-type": invocation.content_type,
                "accept": invocation.accept,
                **invocation.trace.propagation_headers(),
            },
        )
        if inspect.isawaitable(result):
            raise RuntimeError("async HTTP transport must be called through ainvoke")
        return result

    async def ainvoke(
        self,
        target: RuntimeHostTarget,
        invocation: RuntimeInvocation,
    ) -> RuntimeResponse:
        return await _await_if_needed(
            self._invoke(
                self._endpoint(target),
                invocation.payload_bytes(),
                {
                    "content-type": invocation.content_type,
                    "accept": invocation.accept,
                    **invocation.trace.propagation_headers(),
                },
            )
        )

    @staticmethod
    def _endpoint(target: RuntimeHostTarget) -> str:
        if target.kind is not RuntimeHostKind.HTTP_CONTAINER or target.endpoint_url is None:
            raise ValueError("HTTP-container adapter requires an HTTPS endpoint target")
        return target.endpoint_url


class LocalHostAdapter:
    """Explicit local/test adapter with no cloud provider dependency."""

    def __init__(self, invoke: LocalInvoke) -> None:
        self._invoke = invoke

    def invoke(self, target: RuntimeHostTarget, invocation: RuntimeInvocation) -> RuntimeResponse:
        if target.kind is not RuntimeHostKind.LOCAL:
            raise ValueError("local adapter requires a local runtime target")
        result = self._invoke(invocation)
        if inspect.isawaitable(result):
            raise RuntimeError("async local transport must be called through ainvoke")
        return result

    async def ainvoke(
        self,
        target: RuntimeHostTarget,
        invocation: RuntimeInvocation,
    ) -> RuntimeResponse:
        if target.kind is not RuntimeHostKind.LOCAL:
            raise ValueError("local adapter requires a local runtime target")
        return await _await_if_needed(self._invoke(invocation))
