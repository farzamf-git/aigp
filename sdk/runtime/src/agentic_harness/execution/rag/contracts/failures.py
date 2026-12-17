"""Stable, content-free RAG failure contracts and exceptions."""

from __future__ import annotations

from enum import StrEnum

from pydantic import Field

from agentic_harness.shared.contracts import ImmutableSchema


class RAGFailureCode(StrEnum):
    """Portable failure categories independent of provider exceptions."""

    INVALID_REQUEST = "invalid_request"
    SCOPE_EXPIRED = "scope_expired"
    AUTHORIZATION_DENIED = "authorization_denied"
    CORPUS_NOT_PERMITTED = "corpus_not_permitted"
    UNSUPPORTED_CAPABILITY = "unsupported_capability"
    INACTIVE_REVISION = "inactive_revision"
    TENANCY_VIOLATION = "tenancy_violation"
    PROVIDER_UNAVAILABLE = "provider_unavailable"
    PROVIDER_MALFORMED_RESPONSE = "provider_malformed_response"
    DOCUMENT_NOT_FOUND = "document_not_found"


class RAGFailure(ImmutableSchema):
    """Safe failure payload suitable for evidence and API boundaries."""

    code: RAGFailureCode
    stage: str = Field(min_length=1, max_length=64)
    retryable: bool = False
    provider_error_type: str | None = Field(default=None, min_length=1, max_length=128)


class RAGError(RuntimeError):
    """Base exception carrying only a stable, content-free failure."""

    def __init__(self, failure: RAGFailure) -> None:
        super().__init__(f"{failure.stage}:{failure.code}")
        self.failure = failure


class RAGValidationError(RAGError):
    """Request, scope, corpus, or response validation failed."""


class RAGAuthorizationError(RAGError):
    """The current authority did not permit the exact operation."""


class RAGUnsupportedError(RAGError):
    """The Release-1 profile or selected provider lacks a required capability."""


class RAGProviderError(RAGError):
    """A provider failed without leaking its exception message."""


__all__ = [
    "RAGAuthorizationError",
    "RAGError",
    "RAGFailure",
    "RAGFailureCode",
    "RAGProviderError",
    "RAGUnsupportedError",
    "RAGValidationError",
]
