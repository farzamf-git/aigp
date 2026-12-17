"""Bounded AgentCore Memory visibility and deletion confirmation."""

from __future__ import annotations

import time
from dataclasses import dataclass

from agentic_harness.execution.memory.contracts.ports import LongTermMemoryStore
from agentic_harness.execution.memory.errors import (
    MemoryAccessDeniedError,
    MemoryProviderError,
    MemoryValidationError,
)


@dataclass(frozen=True, slots=True)
class MemoryConsistencyPolicy:
    """Polling policy for acknowledged AgentCore data-plane mutations."""

    visibility_attempts: int = 8
    deletion_attempts: int = 6
    absence_attempts: int = 8
    absence_confirmations: int = 3
    require_list_absence: bool = False
    delay_seconds: float = 1.0

    def __post_init__(self) -> None:
        if self.visibility_attempts < 1 or self.deletion_attempts < 1 or self.absence_attempts < 1:
            raise ValueError("memory consistency attempts must be positive")
        if not 1 <= self.absence_confirmations <= self.absence_attempts:
            raise ValueError(
                "memory absence confirmations must be positive and fit within the attempt budget"
            )
        if self.delay_seconds < 0:
            raise ValueError("memory consistency delay cannot be negative")


@dataclass(frozen=True, slots=True)
class MemoryConsistencyResult:
    """Machine-readable outcome from one consistency barrier."""

    confirmed: bool
    attempts: int


class AgentCoreMemoryConsistency:
    """Own AgentCore's acknowledged-before-visible consistency semantics."""

    _AUTHORIZATION_CODES = frozenset(
        {"AccessDeniedException", "ForbiddenException", "UnauthorizedException"}
    )
    _CONSISTENCY_VALIDATION_CODES = frozenset({"BadRequestException", "ValidationException"})
    _PERMANENT_VALIDATION_CODES = frozenset(
        {
            "InvalidInputException",
            "InvalidParameterException",
            "InvalidParameterValueException",
        }
    )
    _TRANSIENT_DELETE_CODES = frozenset(
        {
            "InternalServerException",
            "ServiceException",
            "ServiceUnavailableException",
            "ThrottledException",
            "ThrottlingException",
            "TooManyRequestsException",
        }
    )

    def __init__(
        self,
        store: LongTermMemoryStore,
        *,
        policy: MemoryConsistencyPolicy | None = None,
        sleep=time.sleep,
    ) -> None:
        self._store = store
        self._policy = policy or MemoryConsistencyPolicy()
        self._sleep = sleep

    def wait_visible(self, record_id: str, *, namespace: str) -> MemoryConsistencyResult:
        """Wait until an acknowledged record is readable from its exact namespace."""

        for attempt in range(1, self._policy.visibility_attempts + 1):
            try:
                record = self._store.get_record(record_id, namespace=namespace)
                if record is not None and record.record_id == record_id:
                    return MemoryConsistencyResult(True, attempt)
            except MemoryProviderError as error:
                if not error.retryable and error.code not in self._CONSISTENCY_VALIDATION_CODES:
                    raise
            self._pause(attempt, self._policy.visibility_attempts)
        return MemoryConsistencyResult(False, self._policy.visibility_attempts)

    def wait_absent(self, record_id: str, *, namespace: str) -> MemoryConsistencyResult:
        """Require stable absence from the configured authoritative views."""

        confirmations = 0
        for attempt in range(1, self._policy.absence_attempts + 1):
            if self._observe_absent(record_id, namespace=namespace):
                confirmations += 1
            else:
                confirmations = 0
            if confirmations >= self._policy.absence_confirmations:
                return MemoryConsistencyResult(True, attempt)
            self._pause(attempt, self._policy.absence_attempts)
        return MemoryConsistencyResult(False, self._policy.absence_attempts)

    def delete_and_confirm_absent(
        self,
        record_id: str,
        *,
        namespace: str,
    ) -> MemoryConsistencyResult:
        """Converge one exact deletion and confirm stable provider-side absence."""

        delete_attempts = 0
        confirmations = 0
        for observation in range(1, self._policy.absence_attempts + 1):
            if delete_attempts == 0:
                delete_attempts = self._delete_once_with_budget(
                    record_id,
                    namespace=namespace,
                    attempts_used=delete_attempts,
                )
            absent = self._observe_absent(record_id, namespace=namespace)
            if absent:
                confirmations += 1
                if confirmations >= self._policy.absence_confirmations:
                    return MemoryConsistencyResult(True, observation)
            else:
                confirmations = 0
                if delete_attempts < self._policy.deletion_attempts:
                    delete_attempts = self._delete_once_with_budget(
                        record_id,
                        namespace=namespace,
                        attempts_used=delete_attempts,
                    )
            self._pause(observation, self._policy.absence_attempts)
        return MemoryConsistencyResult(False, self._policy.absence_attempts)

    def _delete_once_with_budget(
        self,
        record_id: str,
        *,
        namespace: str,
        attempts_used: int,
    ) -> int:
        """Issue or retry one deletion without exceeding the policy budget."""

        attempt = attempts_used
        while attempt < self._policy.deletion_attempts:
            attempt += 1
            try:
                self._store.delete_record(record_id, namespace=namespace)
                return attempt
            except MemoryProviderError as error:
                if (
                    not self._is_transient_delete_failure(error)
                    or attempt >= self._policy.deletion_attempts
                ):
                    raise
                self._pause(attempt, self._policy.deletion_attempts)
        return attempt

    def _observe_absent(self, record_id: str, *, namespace: str) -> bool:
        """Observe exact absence and, when requested, namespace-list convergence.

        AgentCore can acknowledge deletion and make ``GetMemoryRecord`` return
        not found while ``ListMemoryRecords`` continues to expose a stale
        summary. Exact-ID absence is therefore authoritative by default.
        Consumers that must reuse or externally enumerate the namespace can
        opt into the slower list-convergence barrier.
        """

        exact_absent = False
        try:
            exact_absent = self._store.get_record(record_id, namespace=namespace) is None
        except MemoryValidationError as error:
            exact_absent = (
                error.operation == "get_memory_record"
                and error.code in self._CONSISTENCY_VALIDATION_CODES
            )
            if not exact_absent:
                raise
        except MemoryProviderError as error:
            if not error.retryable:
                raise
        if not exact_absent or not self._policy.require_list_absence:
            return exact_absent

        try:
            page = self._store.list_records(namespace=namespace, max_results=100)
            return all(item.record_id != record_id for item in page.records)
        except MemoryProviderError as error:
            if not error.retryable:
                raise
        return False

    def _is_transient_delete_failure(self, error: MemoryProviderError) -> bool:
        if (
            isinstance(error, MemoryAccessDeniedError)
            or error.code in self._AUTHORIZATION_CODES
            or error.code in self._PERMANENT_VALIDATION_CODES
        ):
            return False
        if isinstance(error, MemoryValidationError):
            return (
                error.operation == "delete_memory_record"
                and error.code in self._CONSISTENCY_VALIDATION_CODES
            )
        return error.retryable or error.code in self._TRANSIENT_DELETE_CODES

    def _pause(self, attempt: int, limit: int) -> None:
        if attempt < limit:
            self._sleep(self._policy.delay_seconds)


__all__ = [
    "AgentCoreMemoryConsistency",
    "MemoryConsistencyPolicy",
    "MemoryConsistencyResult",
]
