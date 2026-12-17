"""Direct AgentCore Runtime data-plane invoker with bounded body handling."""

from __future__ import annotations

import asyncio
from collections.abc import Callable, Mapping
from typing import Any, Protocol

from agentic_harness.execution.runtime.agentcore.context.propagation import (
    format_baggage,
    merge_trace_context,
    parse_baggage,
)
from agentic_harness.execution.runtime.agentcore.errors import (
    RuntimeAuthorizationError,
    RuntimeNotFoundError,
    RuntimeProtocolError,
    RuntimeResponseTooLargeError,
    RuntimeServiceError,
    RuntimeThrottledError,
    RuntimeTransportError,
    RuntimeValidationError,
)
from agentic_harness.shared.config import AwsEnvironment, client_kwargs
from agentic_harness.shared.contracts.execution import (
    RuntimeInvocation,
    RuntimeRef,
    RuntimeResponse,
    TraceContext,
)
from agentic_harness.shared.contracts.execution.ports import PropagationInjector


class AgentCoreDataClient(Protocol):
    """Structural subset of the boto3 AgentCore data-plane client."""

    def invoke_agent_runtime(self, **kwargs: Any) -> dict[str, Any]: ...

    def stop_runtime_session(self, **kwargs: Any) -> dict[str, Any]: ...


ClientFactory = Callable[[], AgentCoreDataClient]


def _request_id(response: Mapping[str, Any]) -> str | None:
    metadata = response.get("ResponseMetadata") or {}
    return metadata.get("RequestId")


def _read_and_close(body: Any, *, limit: int) -> bytes:
    if body is None:
        return b""
    if isinstance(body, bytes):
        data = body
    elif isinstance(body, bytearray):
        data = bytes(body)
    else:
        try:
            try:
                data = body.read(limit + 1)
            except TypeError:
                data = body.read()
        finally:
            close = getattr(body, "close", None)
            if callable(close):
                close()
    if isinstance(data, str):
        data = data.encode("utf-8")
    if not isinstance(data, bytes):
        raise RuntimeProtocolError("AgentCore returned a non-byte response body")
    if len(data) > limit:
        raise RuntimeResponseTooLargeError(
            f"runtime response exceeds configured {limit}-byte limit"
        )
    return data


def _transport_error(error: Any) -> RuntimeTransportError:
    response = getattr(error, "response", {}) or {}
    detail = response.get("Error") or {}
    metadata = response.get("ResponseMetadata") or {}
    code = str(detail.get("Code") or type(error).__name__)
    status = metadata.get("HTTPStatusCode")
    request_id = metadata.get("RequestId")
    kwargs = {
        "error_code": code,
        "status_code": status,
        "request_id": request_id,
    }
    message = f"AgentCore Runtime operation failed ({code})"
    if code in {"AccessDeniedException", "UnauthorizedException"} or status in {401, 403}:
        return RuntimeAuthorizationError(message, **kwargs)
    if code == "ResourceNotFoundException" or status == 404:
        return RuntimeNotFoundError(message, **kwargs)
    if code in {"ThrottlingException", "ServiceQuotaExceededException"} or status == 429:
        return RuntimeThrottledError(message, **kwargs)
    if code in {"ValidationException", "ParamValidationError"} or status == 400:
        return RuntimeValidationError(message, **kwargs)
    if code in {"InternalServerException", "ServiceUnavailableException"} or (
        isinstance(status, int) and status >= 500
    ):
        return RuntimeServiceError(message, **kwargs)
    return RuntimeTransportError(message, **kwargs)


class AgentCoreRuntimeInvoker:
    """Invoke a known runtime directly through the AgentCore data plane.

    The caller supplies the runtime reference. Discovery belongs to registry,
    gateway-mediated invocation belongs to gateway, and retries belong to an
    idempotency-aware caller. The default boto3 client disables SDK retries.
    """

    def __init__(
        self,
        *,
        client: AgentCoreDataClient | None = None,
        client_factory: ClientFactory | None = None,
        region_name: str | AwsEnvironment | None = None,
        propagation_injector: PropagationInjector | None = None,
        connect_timeout_seconds: float = 5.0,
        read_timeout_seconds: float = 900.0,
        max_response_bytes: int = 20_971_520,
    ) -> None:
        if client is not None and client_factory is not None:
            raise ValueError("provide client or client_factory, not both")
        if max_response_bytes < 1:
            raise ValueError("max_response_bytes must be positive")
        self._client = client
        self._client_factory = client_factory
        self._client_kwargs = client_kwargs(region_name) if region_name is not None else {}
        self._propagation_injector = propagation_injector
        self._connect_timeout = connect_timeout_seconds
        self._read_timeout = read_timeout_seconds
        self._max_response_bytes = max_response_bytes

    def _get_client(self) -> AgentCoreDataClient:
        if self._client is not None:
            return self._client
        if self._client_factory is not None:
            self._client = self._client_factory()
            return self._client
        try:
            import boto3
            from botocore.config import Config
        except ImportError as exc:
            raise RuntimeTransportError(
                "boto3 is required for direct AgentCore Runtime invocation"
            ) from exc
        self._client = boto3.client(
            "bedrock-agentcore",
            config=Config(
                retries={"total_max_attempts": 1, "mode": "standard"},
                connect_timeout=self._connect_timeout,
                read_timeout=self._read_timeout,
                user_agent_appid="agentic-agentcore-runtime/0.1.0",
            ),
            **self._client_kwargs,
        )
        return self._client

    def _request(self, invocation: RuntimeInvocation) -> dict[str, Any]:
        if invocation.runtime is None:
            raise RuntimeProtocolError("remote invocation requires a runtime reference")
        injected = self._propagation_injector() if self._propagation_injector else None
        trace = merge_trace_context(invocation.trace, injected)
        baggage = parse_baggage(trace.baggage)
        if invocation.journey_id is not None:
            baggage.setdefault("agentic.journey_id", invocation.journey_id)
            baggage.setdefault("journey_id", invocation.journey_id)
            baggage.setdefault("application_job_id", invocation.journey_id)
            trace = trace.model_copy(update={"baggage": format_baggage(baggage)})
        request: dict[str, Any] = {
            "agentRuntimeArn": invocation.runtime.identifier,
            "payload": invocation.payload_bytes(),
            "contentType": invocation.content_type,
            "accept": invocation.accept,
        }
        if invocation.runtime.qualifier is not None:
            request["qualifier"] = invocation.runtime.qualifier
        if invocation.runtime.account_id is not None:
            request["accountId"] = invocation.runtime.account_id
        if invocation.session is not None:
            request["runtimeSessionId"] = invocation.session.session_id
            if invocation.session.user_id is not None:
                request["runtimeUserId"] = invocation.session.user_id
            if invocation.session.mcp_session_id is not None:
                request["mcpSessionId"] = invocation.session.mcp_session_id
        if invocation.mcp is not None:
            if invocation.mcp.protocol_version is not None:
                request["mcpProtocolVersion"] = invocation.mcp.protocol_version
            if invocation.mcp.method is not None:
                request["mcpMethod"] = invocation.mcp.method
            if invocation.mcp.name is not None:
                request["mcpName"] = invocation.mcp.name
        trace_values = {
            "traceId": trace.trace_id,
            "traceParent": trace.trace_parent,
            "traceState": trace.trace_state,
            "baggage": trace.baggage,
        }
        request.update({key: value for key, value in trace_values.items() if value is not None})
        return request

    def invoke(self, invocation: RuntimeInvocation) -> RuntimeResponse:
        """Invoke once, fully consume the response stream, and close it."""

        client = self._get_client()
        request = self._request(invocation)
        try:
            response = client.invoke_agent_runtime(**request)
        except Exception as exc:
            try:
                from botocore.exceptions import ClientError
            except ImportError:
                raise
            if isinstance(exc, ClientError):
                raise _transport_error(exc) from exc
            raise

        status = int(response.get("statusCode") or 200)
        request_id = _request_id(response)
        body = _read_and_close(response.get("response"), limit=self._max_response_bytes)
        if status >= 400:
            synthetic = type("AgentCoreStatusError", (Exception,), {})(
                f"runtime returned HTTP {status}"
            )
            synthetic.response = {
                "Error": {"Code": f"RuntimeHttp{status}"},
                "ResponseMetadata": {
                    "HTTPStatusCode": status,
                    "RequestId": request_id,
                },
            }
            raise _transport_error(synthetic)

        return RuntimeResponse(
            body=body,
            content_type=str(response.get("contentType") or invocation.accept),
            status_code=status,
            session_id=response.get("runtimeSessionId"),
            mcp_session_id=response.get("mcpSessionId"),
            mcp_protocol_version=response.get("mcpProtocolVersion"),
            trace=TraceContext(
                trace_id=response.get("traceId"),
                trace_parent=response.get("traceParent"),
                trace_state=response.get("traceState"),
                baggage=response.get("baggage"),
            ),
            request_id=request_id,
        )

    async def ainvoke(self, invocation: RuntimeInvocation) -> RuntimeResponse:
        """Run the synchronous boto3 operation without blocking the event loop."""

        return await asyncio.to_thread(self.invoke, invocation)

    def stop_session(
        self,
        runtime: RuntimeRef,
        session_id: str,
        *,
        client_token: str | None = None,
    ) -> int:
        """Stop one known runtime session; no discovery or lifecycle polling."""

        request: dict[str, Any] = {
            "agentRuntimeArn": runtime.identifier,
            "runtimeSessionId": session_id,
        }
        if runtime.qualifier is not None:
            request["qualifier"] = runtime.qualifier
        if client_token is not None:
            request["clientToken"] = client_token
        try:
            response = self._get_client().stop_runtime_session(**request)
        except Exception as exc:
            try:
                from botocore.exceptions import ClientError
            except ImportError:
                raise
            if isinstance(exc, ClientError):
                raise _transport_error(exc) from exc
            raise
        return int(response.get("statusCode") or 200)
