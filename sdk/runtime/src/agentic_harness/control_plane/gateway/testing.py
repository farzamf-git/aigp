"""Deterministic gateway fakes for unit and contract tests."""

from __future__ import annotations

from typing import Any

from agentic_harness.control_plane.gateway.transport.http import GatewayHttpResponse, HttpTransport


class StaticSigner:
    """Signer that records inputs and adds a non-secret test Authorization header."""

    def __init__(self) -> None:
        self.requests: list[dict[str, Any]] = []

    def __call__(self, **kwargs: Any) -> dict[str, str]:
        self.requests.append(dict(kwargs))
        headers = dict(kwargs.get("headers") or {})
        headers["Authorization"] = "AWS4-HMAC-SHA256 test-signature"
        return headers


class RecordingTransport(HttpTransport):
    """Queue responses and record every bounded transport request."""

    def __init__(self, responses: list[GatewayHttpResponse]) -> None:
        super().__init__()
        self.responses = list(responses)
        self.requests: list[dict[str, Any]] = []

    def post(self, **kwargs: Any) -> GatewayHttpResponse:
        self.requests.append(dict(kwargs))
        if not self.responses:
            raise AssertionError("RecordingTransport has no queued response")
        return self.responses.pop(0)


def json_response(
    payload: str,
    *,
    status_code: int = 200,
    headers: dict[str, str] | None = None,
) -> GatewayHttpResponse:
    return GatewayHttpResponse(
        status_code=status_code,
        headers={"content-type": "application/json", **dict(headers or {})},
        text=payload,
    )
