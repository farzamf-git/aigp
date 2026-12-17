"""Sanitized failure translation for the Bedrock Managed KB provider."""

from __future__ import annotations

import re
from typing import Any

from agentic_harness.execution.rag.contracts import (
    RAGFailure,
    RAGFailureCode,
    RAGProviderError,
)

_SAFE_REQUEST_ID = re.compile(r"^[A-Za-z0-9._:/=-]{1,160}$")

_FAILURES: dict[str, tuple[RAGFailureCode, bool]] = {
    "AccessDeniedException": (RAGFailureCode.AUTHORIZATION_DENIED, False),
    "ConflictException": (RAGFailureCode.INVALID_REQUEST, False),
    "DependencyFailedException": (RAGFailureCode.PROVIDER_UNAVAILABLE, True),
    "InternalServerException": (RAGFailureCode.PROVIDER_UNAVAILABLE, True),
    "ModelTimeoutException": (RAGFailureCode.PROVIDER_UNAVAILABLE, True),
    "ResourceNotFoundException": (RAGFailureCode.PROVIDER_UNAVAILABLE, False),
    "ServiceQuotaExceededException": (RAGFailureCode.PROVIDER_UNAVAILABLE, False),
    "ServiceUnavailableException": (RAGFailureCode.PROVIDER_UNAVAILABLE, True),
    "ThrottlingException": (RAGFailureCode.PROVIDER_UNAVAILABLE, True),
    "ValidationException": (RAGFailureCode.INVALID_REQUEST, False),
    "ConnectTimeoutError": (RAGFailureCode.PROVIDER_UNAVAILABLE, True),
    "EndpointConnectionError": (RAGFailureCode.PROVIDER_UNAVAILABLE, True),
    "ReadTimeoutError": (RAGFailureCode.PROVIDER_UNAVAILABLE, True),
}


def safe_aws_request_id(value: object) -> str | None:
    """Return a support-safe AWS request id or ``None``."""

    if not isinstance(value, str):
        return None
    normalized = value.strip()
    return normalized if _SAFE_REQUEST_ID.fullmatch(normalized) else None


def provider_error(operation: str, error: BaseException) -> RAGProviderError:
    """Translate a botocore-shaped exception without exposing its message."""

    response = getattr(error, "response", None)
    response = response if isinstance(response, dict) else {}
    details = response.get("Error")
    details = details if isinstance(details, dict) else {}
    provider_code = str(details.get("Code") or type(error).__name__)[:128]
    failure_code, retryable = _FAILURES.get(
        provider_code,
        (RAGFailureCode.PROVIDER_UNAVAILABLE, False),
    )
    translated = RAGProviderError(
        RAGFailure(
            code=failure_code,
            stage=operation,
            retryable=retryable,
            provider_error_type=provider_code,
        )
    )
    translated.provider_request_ref = _request_id(response)
    return translated


def malformed_response(
    operation: str,
    *,
    request_id: str | None = None,
) -> RAGProviderError:
    """Create a content-free response-contract failure."""

    translated = RAGProviderError(
        RAGFailure(
            code=RAGFailureCode.PROVIDER_MALFORMED_RESPONSE,
            stage=operation,
            provider_error_type="InvalidProviderResponse",
        )
    )
    translated.provider_request_ref = safe_aws_request_id(request_id)
    return translated


def _request_id(response: dict[str, Any]) -> str | None:
    metadata = response.get("ResponseMetadata")
    metadata = metadata if isinstance(metadata, dict) else {}
    return safe_aws_request_id(metadata.get("RequestId") or metadata.get("RequestID"))
