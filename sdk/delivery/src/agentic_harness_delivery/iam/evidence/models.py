"""Content-free evidence emitted by IAM planning and lifecycle operations."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum


class IamOperationStatus(StrEnum):
    """Normalized IAM operation status."""

    PLANNED = "planned"
    APPLIED = "applied"
    SKIPPED = "skipped"
    FAILED = "failed"
    DELETED = "deleted"


@dataclass(frozen=True, slots=True)
class IamOperationEvidence:
    """Safe IAM evidence containing no policy body, identity, or credentials."""

    operation: str
    status: IamOperationStatus
    role_ref: str
    change_count: int = 0
    finding_codes: tuple[str, ...] = ()
    correlation_ref: str | None = None
    error_code: str | None = None
