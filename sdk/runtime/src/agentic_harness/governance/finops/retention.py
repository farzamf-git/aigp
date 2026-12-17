"""Persistent financial evidence is separate from logical request expiry.

Version 1 never arms physical TTL on an accounting or idempotency obligation.
It grants no mutation authority and defines no deletion or claim-reuse path.
Legacy rows keep their existing read contract; migration is a separate action.
"""

from __future__ import annotations

from collections.abc import Mapping
from decimal import Decimal
from typing import Any

PERSISTENT_STORAGE_RETENTION_VERSION = 1


def validate_persistent_storage_retention(item: Mapping[str, Any]) -> None:
    """Reject unknown versions and records mixing durable storage with TTL."""
    version = item.get("storage_retention_version")
    if (
        type(version) not in (int, Decimal)
        or (isinstance(version, Decimal) and not version.is_finite())
        or version != PERSISTENT_STORAGE_RETENTION_VERSION
        or "ttl" in item
    ):
        raise ValueError("Persistent accounting storage requires version 1 and no physical ttl")
