"""Bounded streaming sanitization that runs before evidence persistence."""

from __future__ import annotations

import codecs
import hashlib
import re
from collections.abc import Iterable
from dataclasses import dataclass

_REDACTED = "[REDACTED]"
_TRUNCATED = "\n[TRUNCATED BY AGENTIC TESTING]\n"
_PRIVATE_KEY = re.compile(
    r"-----BEGIN [A-Z0-9 ]*PRIVATE KEY-----.*?-----END [A-Z0-9 ]*PRIVATE KEY-----",
    re.DOTALL,
)
_BEARER_TOKEN = re.compile(r"(?i)\b(Bearer)\s+[A-Za-z0-9._~+/=-]+")
_SENSITIVE_ASSIGNMENT = re.compile(
    r"""(?ix)
    \b(
        api[_-]?key|access[_-]?key|secret(?:[_-]?key)?|client[_-]?secret|
        password|passwd|authorization|token|access[_-]?token|refresh[_-]?token|
        session[_-]?token|id[_-]?token|credential
    )
    (\s*[:=]\s*)
    (?:
        "(?:\\.|[^"\\])*"|
        '(?:\\.|[^'\\])*'|
        [^\s,;}\]]+
    )
    """
)
_AWS_ACCESS_KEY = re.compile(r"\b(?:AKIA|ASIA)[A-Z0-9]{16}\b")
_EMAIL = re.compile(r"(?<![\w.+-])[\w.+-]+@[\w-]+(?:\.[\w-]+)+")
_SSN = re.compile(r"\b\d{3}-\d{2}-\d{4}\b")
_CARD = re.compile(r"\b(?:\d[ -]*?){13,19}\b")


@dataclass(frozen=True, slots=True)
class SanitizationPolicy:
    """Fail-closed limits and caller-known secrets for evidence collection."""

    max_input_bytes: int = 1_048_576
    max_output_characters: int = 131_072
    explicit_secrets: tuple[str, ...] = ()

    def __post_init__(self) -> None:
        if self.max_input_bytes < 1:
            raise ValueError("max_input_bytes must be positive")
        if self.max_output_characters < len(_TRUNCATED):
            raise ValueError("max_output_characters is too small for truncation metadata")
        if any(not secret for secret in self.explicit_secrets):
            raise ValueError("explicit secrets must be non-empty")


@dataclass(frozen=True, slots=True)
class SanitizedEvidence:
    """Sanitized and bounded text plus content-addressing metadata."""

    text: str
    digest: str
    input_bytes: int
    redaction_count: int
    truncated: bool


def _redact(text: str, explicit_secrets: tuple[str, ...]) -> tuple[str, int]:
    count = 0

    def replace(pattern: re.Pattern[str], replacement: str) -> None:
        nonlocal count, text
        text, substitutions = pattern.subn(replacement, text)
        count += substitutions

    replace(_PRIVATE_KEY, "[REDACTED_PRIVATE_KEY]")
    replace(_BEARER_TOKEN, r"\1 [REDACTED]")
    replace(_SENSITIVE_ASSIGNMENT, rf"\1\2{_REDACTED}")
    replace(_AWS_ACCESS_KEY, "[REDACTED_AWS_ACCESS_KEY]")
    replace(_EMAIL, "[REDACTED_EMAIL]")
    replace(_SSN, "[REDACTED_SSN]")
    replace(_CARD, "[REDACTED_PAYMENT_CARD]")

    for secret in sorted(set(explicit_secrets), key=len, reverse=True):
        substitutions = text.count(secret)
        if substitutions:
            text = text.replace(secret, _REDACTED)
            count += substitutions
    return text, count


class StreamingEvidenceSanitizer:
    """Consume byte or text chunks without ever exposing an unsanitized artifact."""

    def __init__(self, policy: SanitizationPolicy | None = None) -> None:
        self._policy = policy or SanitizationPolicy()
        self._decoder = codecs.getincrementaldecoder("utf-8")(errors="replace")
        self._parts: list[str] = []
        self._input_bytes = 0
        self._input_truncated = False
        self._finished = False

    def feed(self, chunk: str | bytes) -> None:
        """Accept a chunk into bounded memory; no chunk is persisted by this class."""

        if self._finished:
            raise RuntimeError("cannot feed a finalized sanitizer")
        encoded = chunk.encode("utf-8") if isinstance(chunk, str) else bytes(chunk)
        remaining = self._policy.max_input_bytes - self._input_bytes
        if remaining <= 0:
            self._input_truncated = True
            return
        accepted = encoded[:remaining]
        self._input_bytes += len(accepted)
        self._input_truncated = self._input_truncated or len(encoded) > len(accepted)
        self._parts.append(self._decoder.decode(accepted, final=False))

    def finish(self) -> SanitizedEvidence:
        """Finalize, redact, bound, and digest the collected evidence exactly once."""

        if self._finished:
            raise RuntimeError("sanitizer has already been finalized")
        self._finished = True
        self._parts.append(self._decoder.decode(b"", final=True))
        sanitized, redaction_count = _redact(
            "".join(self._parts),
            self._policy.explicit_secrets,
        )
        output_truncated = len(sanitized) > self._policy.max_output_characters
        truncated = self._input_truncated or output_truncated
        if truncated:
            prefix_size = self._policy.max_output_characters - len(_TRUNCATED)
            sanitized = sanitized[:prefix_size] + _TRUNCATED
        digest = hashlib.sha256(sanitized.encode("utf-8")).hexdigest()
        return SanitizedEvidence(
            text=sanitized,
            digest=digest,
            input_bytes=self._input_bytes,
            redaction_count=redaction_count,
            truncated=truncated,
        )


def sanitize_stream(
    chunks: Iterable[str | bytes],
    *,
    policy: SanitizationPolicy | None = None,
) -> SanitizedEvidence:
    """Sanitize a bounded iterable of output chunks before returning evidence."""

    sanitizer = StreamingEvidenceSanitizer(policy)
    for chunk in chunks:
        sanitizer.feed(chunk)
    return sanitizer.finish()


def sanitize_text(
    text: str,
    *,
    policy: SanitizationPolicy | None = None,
) -> SanitizedEvidence:
    """Sanitize one text value through the same streaming implementation."""

    return sanitize_stream((text,), policy=policy)
