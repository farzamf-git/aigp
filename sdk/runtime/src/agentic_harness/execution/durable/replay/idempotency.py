"""Small thread-safe idempotency receipt ledger."""

from __future__ import annotations

from threading import RLock
from typing import Any

from agentic_harness.execution.durable.errors import IdempotencyConflictError


class IdempotencyLedger:
    """Records command digests and results, rejecting semantic key reuse."""

    def __init__(self) -> None:
        self._receipts: dict[tuple[str, str], tuple[str, Any]] = {}
        self._lock = RLock()

    def lookup(
        self,
        operation: str,
        key: str,
        request_digest: str,
    ) -> tuple[bool, Any]:
        with self._lock:
            receipt = self._receipts.get((operation, key))
            if receipt is None:
                return False, None
            stored_digest, result = receipt
            if stored_digest != request_digest:
                raise IdempotencyConflictError(
                    f"idempotency key {key!r} was reused for a different {operation} request"
                )
            return True, result

    def record(
        self,
        operation: str,
        key: str,
        request_digest: str,
        result: Any,
    ) -> Any:
        with self._lock:
            found, existing = self.lookup(operation, key, request_digest)
            if found:
                return existing
            self._receipts[(operation, key)] = (request_digest, result)
            return result


__all__ = ["IdempotencyLedger"]
