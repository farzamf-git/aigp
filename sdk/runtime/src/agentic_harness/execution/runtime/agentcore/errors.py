"""Sanitized, typed failures for AgentCore hosting and invocation."""

from __future__ import annotations


class AgenticRuntimeError(RuntimeError):
    """Base class for reusable runtime failures."""


class RuntimeConfigurationError(AgenticRuntimeError):
    """A runtime model or host composition is invalid."""


class RuntimeHostError(AgenticRuntimeError):
    """The local AgentCore host could not be created or used."""


class RuntimeProtocolError(AgenticRuntimeError):
    """A request or response violates its declared runtime protocol."""


class RuntimeTransportError(AgenticRuntimeError):
    """The AgentCore data-plane operation failed."""

    def __init__(
        self,
        message: str,
        *,
        error_code: str | None = None,
        status_code: int | None = None,
        request_id: str | None = None,
    ) -> None:
        super().__init__(message)
        self.error_code = error_code
        self.status_code = status_code
        self.request_id = request_id


class RuntimeAuthorizationError(RuntimeTransportError):
    """The caller is not authorized to invoke the runtime."""


class RuntimeNotFoundError(RuntimeTransportError):
    """The runtime or endpoint does not exist."""


class RuntimeThrottledError(RuntimeTransportError):
    """AgentCore throttled the invocation."""


class RuntimeValidationError(RuntimeTransportError):
    """AgentCore rejected the invocation parameters."""


class RuntimeServiceError(RuntimeTransportError):
    """AgentCore encountered a service-side failure."""


class RuntimeResponseTooLargeError(RuntimeProtocolError):
    """The runtime response exceeded the configured safety bound."""
