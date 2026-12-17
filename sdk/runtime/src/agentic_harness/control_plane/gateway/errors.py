"""Normalized gateway errors that never expose credentials or response bodies."""

from uuid import uuid4


class GatewayError(RuntimeError):
    """Base error for an AgentCore Gateway operation."""

    # Deprecated (deprecations.toml "client-side-model-route-switching"): never set. The native Gateway fallback
    # (owner decision A) owns rule R4; the HTTP status stays in the message.
    status_code: int | None = None


class GatewayContractError(GatewayError):
    """A request or response did not satisfy its declared component contract."""


class GatewayAuthorizationError(GatewayError):
    """Identity or authority required by a target definition was unavailable."""


class GatewayTransportError(GatewayError):
    """The HTTPS request failed before a valid protocol response was produced."""


class GatewayPolicySessionInvalidatedError(GatewayTransportError):
    """AgentCore invalidated temporal policy state; callers must not replay."""

    def __init__(self, message: str, *, replacement_session_id: str | None = None) -> None:
        super().__init__(message)
        self.replacement_session_id = replacement_session_id or str(uuid4())


class GatewayThrottledError(GatewayTransportError):
    """AgentCore rejected a request because a native rate limit was exceeded."""

    def __init__(self, message: str, *, retry_after_seconds: float | None = None) -> None:
        super().__init__(message)
        self.retry_after_seconds = retry_after_seconds


class GatewayProtocolError(GatewayError):
    """The gateway returned malformed MCP, JSON, or SSE protocol data."""


class GatewayTargetError(GatewayError):
    """The gateway reached a target, but the target reported an application error."""


class InferenceError(GatewayError):
    """A gateway inference request failed."""
