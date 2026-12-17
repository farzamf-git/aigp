"""Bounded HTTPS transport used by every Gateway target."""

from __future__ import annotations

import json
import re
import time
from collections.abc import Callable, Mapping
from contextlib import contextmanager
from dataclasses import dataclass
from datetime import UTC, datetime
from email.utils import parsedate_to_datetime
from typing import Any
from urllib.parse import urlparse

from agentic_harness.control_plane.gateway.errors import (
    GatewayError,
    GatewayPolicySessionInvalidatedError,
    GatewayThrottledError,
    GatewayTransportError,
)


@dataclass(frozen=True)
class GatewayHttpResponse:
    status_code: int
    headers: Mapping[str, str]
    text: str

    @property
    def is_error(self) -> bool:
        return self.status_code >= 400


class HttpTransport:
    """Sync HTTP transport with injectable clients and strict body bounds."""

    def __init__(
        self,
        *,
        client: Any | None = None,
        client_factory: Callable[..., Any] | None = None,
    ) -> None:
        self._client = client
        self._client_factory = client_factory

    @staticmethod
    def require_https(url: str) -> None:
        if urlparse(url).scheme.lower() != "https":
            raise GatewayTransportError("AgentCore Gateway calls require an HTTPS endpoint")

    def post(
        self,
        *,
        url: str,
        body: bytes,
        headers: Mapping[str, str],
        timeout: float,
        max_request_bytes: int,
        max_response_bytes: int,
    ) -> GatewayHttpResponse:
        self.require_https(url)
        if len(body) > max_request_bytes:
            raise GatewayTransportError("gateway request exceeded the target size limit")

        try:
            # Correlation headers are injected before SigV4 signing. AgentCore's
            # auto-instrumented HTTP client would otherwise rewrite traceparent
            # or baggage after signing, invalidating the canonical request.
            # Suppress only client auto-injection for this call; the existing,
            # signed W3C headers still propagate end to end.
            with _suppress_http_client_instrumentation():
                if self._client is not None:
                    response = _client_post(
                        self._client,
                        url=url,
                        body=body,
                        headers=headers,
                        timeout=timeout,
                    )
                    text = str(response.text)
                else:
                    import httpx

                    factory = self._client_factory or httpx.Client
                    with factory(timeout=timeout) as client:
                        if hasattr(client, "stream"):
                            response, text = _bounded_stream_post(
                                client,
                                url=url,
                                body=body,
                                headers=headers,
                                timeout=timeout,
                                max_response_bytes=max_response_bytes,
                            )
                        else:
                            response = _client_post(
                                client,
                                url=url,
                                body=body,
                                headers=headers,
                                timeout=timeout,
                            )
                            text = str(response.text)
        except GatewayTransportError:
            raise
        except Exception as exc:
            raise GatewayTransportError(
                f"gateway HTTPS request failed ({type(exc).__name__})"
            ) from exc

        if len(text.encode("utf-8")) > max_response_bytes:
            raise GatewayTransportError("gateway response exceeded the target size limit")
        return GatewayHttpResponse(
            status_code=int(response.status_code),
            headers=dict(getattr(response, "headers", {}) or {}),
            text=text,
        )


def _client_post(
    client: Any,
    *,
    url: str,
    body: bytes,
    headers: Mapping[str, str],
    timeout: float,
) -> Any:
    """Call an injected client while retaining compatibility with small test doubles."""

    try:
        return client.post(
            url,
            content=body,
            headers=dict(headers),
            timeout=timeout,
        )
    except TypeError as exc:
        if "timeout" not in str(exc):
            raise
        return client.post(url, content=body, headers=dict(headers))


def _bounded_stream_post(
    client: Any,
    *,
    url: str,
    body: bytes,
    headers: Mapping[str, str],
    timeout: float,
    max_response_bytes: int,
) -> tuple[Any, str]:
    """Read a bounded response and stop once an MCP SSE result is complete.

    AgentCore may keep an SSE connection open after emitting the requested
    JSON-RPC result. A plain ``client.post`` waits for EOF, so heartbeat events
    can keep a deployment verifier blocked indefinitely. Streaming lets the
    client return as soon as a complete result/error event is received while
    still enforcing the invocation's elapsed deadline.
    """

    deadline = time.monotonic() + timeout
    chunks: list[bytes] = []
    size = 0
    with client.stream("POST", url, content=body, headers=dict(headers)) as response:
        content_type = str(response.headers.get("content-type", "")).lower()
        for chunk in response.iter_bytes():
            size += len(chunk)
            if size > max_response_bytes:
                raise GatewayTransportError("gateway response exceeded the target size limit")
            chunks.append(chunk)
            text = b"".join(chunks).decode("utf-8", errors="replace")
            if "text/event-stream" in content_type and _sse_has_terminal_rpc(text):
                return response, text
            if time.monotonic() >= deadline:
                raise GatewayTransportError("gateway HTTPS request exceeded its elapsed timeout")
        return response, b"".join(chunks).decode("utf-8", errors="replace")


def _sse_has_terminal_rpc(text: str) -> bool:
    """Return true when an SSE body contains this request's JSON-RPC terminal event."""

    for line in reversed(text.splitlines()):
        stripped = line.strip()
        if not stripped.startswith("data:"):
            continue
        try:
            payload = json.loads(stripped[len("data:") :].strip())
        except (TypeError, json.JSONDecodeError):
            continue
        if (
            isinstance(payload, dict)
            and payload.get("id") is not None
            and ("result" in payload or "error" in payload)
        ):
            return True
    return False


@contextmanager
def _suppress_http_client_instrumentation():
    """Prevent post-SigV4 header mutation while preserving signed trace headers."""

    try:
        from opentelemetry.instrumentation.utils import suppress_http_instrumentation
    except ImportError:
        yield
        return
    with suppress_http_instrumentation():
        yield


def retry_after_seconds(headers: Mapping[str, str]) -> float | None:
    """Parse a bounded Retry-After delay without trusting response content."""

    raw = next(
        (value for key, value in headers.items() if key.lower() == "retry-after"),
        None,
    )
    if raw is None:
        return None
    try:
        return max(0.0, min(float(raw), 3600.0))
    except ValueError:
        try:
            value = parsedate_to_datetime(raw)
            if value.tzinfo is None:
                value = value.replace(tzinfo=UTC)
            return max(0.0, min((value - datetime.now(UTC)).total_seconds(), 3600.0))
        except (TypeError, ValueError, OverflowError):
            return None


def raise_for_gateway_status(
    response: GatewayHttpResponse,
    message: str,
    *,
    error_type: type[GatewayError] = GatewayTransportError,
    policy_session_id: str | None = None,
) -> None:
    """Raise a typed throttle or sanitized transport error for an HTTP failure."""

    detail = _bounded_error_detail(response.text)
    suffix = f"; {detail}" if detail else ""
    error: GatewayError | None = None
    if response.status_code == 429:
        error = GatewayThrottledError(
            f"{message} (HTTP 429{suffix})",
            retry_after_seconds=retry_after_seconds(response.headers),
        )
    elif (
        response.status_code == 409
        and policy_session_id
        and _provider_error_code(response.text) == "ConflictException"
    ):
        error = GatewayPolicySessionInvalidatedError(f"{message} (HTTP 409{suffix})")
    elif response.is_error:
        error = error_type(f"{message} (HTTP {response.status_code}{suffix})")
    if error is not None:
        raise error


def _bounded_error_detail(text: str) -> str:
    """Extract only a bounded provider error code/message from a JSON response."""

    try:
        payload = json.loads(text)
    except (TypeError, json.JSONDecodeError):
        return ""
    if not isinstance(payload, dict):
        return ""
    error = payload.get("error")
    source = error if isinstance(error, dict) else payload
    code = source.get("code") or source.get("__type") or source.get("type")
    message = error if isinstance(error, str) else source.get("message") or source.get("Message")
    fields = []
    if isinstance(code, str) and code:
        fields.append(f"code={_bounded_plain_text(code, 80)}")
    if isinstance(message, str) and message:
        fields.append(f"message={_bounded_plain_text(message, 240)}")
    return ", ".join(fields)


def _provider_error_code(text: str) -> str | None:
    """Return a normalized AWS error code without retaining provider text."""

    try:
        payload = json.loads(text)
    except (TypeError, json.JSONDecodeError):
        return None
    if not isinstance(payload, dict):
        return None
    error = payload.get("error")
    source = error if isinstance(error, dict) else payload
    raw = source.get("code") or source.get("__type") or source.get("type")
    if not isinstance(raw, str) or not raw:
        return None
    return raw.rsplit("#", 1)[-1].rsplit(":", 1)[-1]


def _bounded_plain_text(value: str, limit: int) -> str:
    """Collapse control/whitespace characters before bounding an error field."""

    return re.sub(r"\s+", " ", value).strip()[:limit]
