"""Content-free findings emitted by context contract validation."""

from __future__ import annotations

from enum import StrEnum

from pydantic import ConfigDict

from agentic_harness.shared.contracts.schema import ImmutableSchema


class ContextFindingCode(StrEnum):
    """Stable classifications emitted by context validation."""

    TOP_LEVEL_PATH_NOT_ALLOWED = "top_level_path_not_allowed"
    NESTED_PATH_NOT_ALLOWED = "nested_path_not_allowed"
    SERIALIZED_BYTES_EXCEEDED = "serialized_bytes_exceeded"
    ESTIMATED_TOKENS_EXCEEDED = "estimated_tokens_exceeded"
    CONTEXT_NOT_SERIALIZABLE = "context_not_serializable"


class ContextFinding(ImmutableSchema):
    """A content-free context validation finding."""

    code: ContextFindingCode
    location: str
    observed: int | None = None
    limit: int | None = None

    model_config = ConfigDict(extra="forbid", frozen=True, strict=True)

    def as_log_fields(self) -> dict[str, str | int | None]:
        """Return a stable mapping safe for logs and evidence adapters."""

        return {
            "code": self.code.value,
            "location": self.location,
            "observed": self.observed,
            "limit": self.limit,
        }


def finding_identifiers(findings: list[ContextFinding]) -> list[str]:
    """Return stable compatibility identifiers without context values."""

    return sorted({finding.location for finding in findings})


__all__ = ["ContextFinding", "ContextFindingCode", "finding_identifiers"]
