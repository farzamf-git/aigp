"""Provider-neutral, deterministic, fail-closed failure classification."""

from __future__ import annotations

import hashlib
import re

from agentic_harness_testing.contracts import FailureClass, FailureClassification
from agentic_harness_testing.evidence import SanitizationPolicy, sanitize_text

_SUMMARY_POLICY = SanitizationPolicy(max_input_bytes=4096, max_output_characters=1024)
_VOLATILE = re.compile(
    r"(?i)\b(?:request|trace|correlation)[-_ ]?id[\s:=]+[a-z0-9-]+|\b[0-9a-f]{8}-"
    r"[0-9a-f-]{27,}\b|\b\d{6,}\b"
)

_CODE_CLASSES: tuple[tuple[frozenset[str], FailureClass], ...] = (
    (
        frozenset(
            {
                "accessdenied",
                "accessdeniedexception",
                "authorizationerror",
                "forbidden",
                "unauthorizedoperation",
            }
        ),
        FailureClass.AUTHORIZATION,
    ),
    (
        frozenset(
            {
                "expiredtoken",
                "expiredtokenexception",
                "invalidclienttokenid",
                "invalidsignatureexception",
                "missingauthenticationtoken",
                "unrecognizedclientexception",
            }
        ),
        FailureClass.AUTHENTICATION,
    ),
    (
        frozenset(
            {
                "throttling",
                "throttlingexception",
                "toomanyrequestsexception",
                "requestlimitexceeded",
                "slowdown",
            }
        ),
        FailureClass.THROTTLING,
    ),
    (
        frozenset({"validationerror", "validationexception", "valueerror", "assertionerror"}),
        FailureClass.VALIDATION,
    ),
    (
        frozenset({"resourcenotfoundexception", "notfound", "keyerror"}),
        FailureClass.CONFIGURATION,
    ),
    (
        frozenset({"unsupportedoperation", "unsupportedoperationexception", "notimplementederror"}),
        FailureClass.UNSUPPORTED,
    ),
    (
        frozenset({"limitexceededexception", "servicequotaexceededexception"}),
        FailureClass.QUOTA,
    ),
    (
        frozenset({"connectionerror", "connectionreseterror", "timeouterror", "readtimeouterror"}),
        FailureClass.TRANSIENT_NETWORK,
    ),
)


def _provider_details(error: BaseException) -> tuple[str | None, int | None]:
    response = getattr(error, "response", None)
    code: str | None = None
    status: int | None = None
    if isinstance(response, dict):
        error_details = response.get("Error")
        if isinstance(error_details, dict) and error_details.get("Code") is not None:
            code = str(error_details["Code"])
        metadata = response.get("ResponseMetadata")
        if isinstance(metadata, dict) and metadata.get("HTTPStatusCode") is not None:
            status = int(metadata["HTTPStatusCode"])
    if code is None:
        candidate = getattr(error, "code", None)
        if candidate is not None:
            code = str(candidate)
    if status is None:
        candidate = getattr(error, "status_code", None)
        if isinstance(candidate, int):
            status = candidate
    return code, status


def _classify(error: BaseException) -> FailureClass:
    code, status = _provider_details(error)
    candidates = {
        error.__class__.__name__.lower().replace("_", ""),
        (code or "").lower().replace("_", ""),
    }
    for known_codes, failure_class in _CODE_CLASSES:
        if candidates & known_codes:
            return failure_class
    if status in {401}:
        return FailureClass.AUTHENTICATION
    if status in {403}:
        return FailureClass.AUTHORIZATION
    if status in {408, 425, 500, 502, 503, 504}:
        return FailureClass.TRANSIENT_NETWORK
    if status == 429:
        return FailureClass.THROTTLING

    message = str(error).lower()
    if "not yet available" in message or "eventual consistency" in message:
        return FailureClass.EVENTUAL_CONSISTENCY
    if "configuration" in message or "missing required" in message:
        return FailureClass.CONFIGURATION
    return FailureClass.UNKNOWN


def failure_fingerprint(error: BaseException, failure_class: FailureClass) -> str:
    """Create a stable fingerprint without retaining volatile or sensitive values."""

    code, status = _provider_details(error)
    sanitized = sanitize_text(str(error), policy=_SUMMARY_POLICY).text
    normalized = _VOLATILE.sub("[VOLATILE]", sanitized).lower()
    payload = "|".join(
        (
            failure_class.value,
            error.__class__.__name__,
            code or "",
            str(status or ""),
            normalized,
        )
    )
    return hashlib.sha256(payload.encode("utf-8")).hexdigest()


def classify_failure(error: BaseException, *, owner: str) -> FailureClassification:
    """Classify an exception using safe provider shapes and a no-retry default."""

    failure_class = _classify(error)
    retryable = failure_class in {
        FailureClass.THROTTLING,
        FailureClass.TRANSIENT_NETWORK,
    }
    safe_message = sanitize_text(str(error), policy=_SUMMARY_POLICY).text
    summary = (
        f"{error.__class__.__name__}: {safe_message}" if safe_message else error.__class__.__name__
    )
    return FailureClassification(
        failure_class=failure_class,
        retryable=retryable,
        owner=owner,
        fingerprint=failure_fingerprint(error, failure_class),
        summary=summary,
    )
