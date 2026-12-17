"""Typed errors raised by reusable memory adapters and workflows."""

from __future__ import annotations


class MemoryError(RuntimeError):
    """Base class for reusable memory failures."""


class MemoryConfigurationError(MemoryError):
    """A resource, namespace, or policy configuration is invalid."""


class MemoryAuthorizationError(MemoryError):
    """A typed authorization or tenant-isolation decision denied access."""


class MemoryProviderError(MemoryError):
    """An external memory provider failed."""

    def __init__(
        self,
        message: str,
        *,
        operation: str | None = None,
        code: str | None = None,
        retryable: bool = False,
    ) -> None:
        self.operation = operation
        self.code = code
        self.retryable = retryable
        super().__init__(message)


class MemoryAccessDeniedError(MemoryProviderError):
    """The caller is not authorized for the memory operation."""


class MemoryNotFoundError(MemoryProviderError):
    """The requested memory resource or record does not exist."""


class MemoryConflictError(MemoryProviderError):
    """A conditional write or concurrent transition conflicted."""


class MemoryThrottledError(MemoryProviderError):
    """The provider throttled a retryable request."""


class MemoryValidationError(MemoryProviderError):
    """The provider rejected an invalid request."""


class PublicationError(MemoryError):
    """A revision-safe long-term publication did not complete."""


class RevisionConflictError(MemoryConflictError):
    """A revision already exists or its status changed concurrently."""
