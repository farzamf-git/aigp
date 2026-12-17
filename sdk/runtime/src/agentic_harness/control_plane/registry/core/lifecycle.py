"""Registry lifecycle state shared across providers."""

from enum import StrEnum


class RegistryRecordStatus(StrEnum):
    """AWS-compatible record lifecycle states."""

    DRAFT = "DRAFT"
    PENDING_APPROVAL = "PENDING_APPROVAL"
    APPROVED = "APPROVED"
    REJECTED = "REJECTED"
    DEPRECATED = "DEPRECATED"
    CREATING = "CREATING"
    UPDATING = "UPDATING"
    CREATE_FAILED = "CREATE_FAILED"
    UPDATE_FAILED = "UPDATE_FAILED"


DISCOVERABLE_STATUSES = frozenset({RegistryRecordStatus.APPROVED})
TERMINAL_FAILURE_STATUSES = frozenset(
    {
        RegistryRecordStatus.REJECTED,
        RegistryRecordStatus.CREATE_FAILED,
        RegistryRecordStatus.UPDATE_FAILED,
    }
)

__all__ = [
    "DISCOVERABLE_STATUSES",
    "RegistryRecordStatus",
    "TERMINAL_FAILURE_STATUSES",
]
