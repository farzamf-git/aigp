"""Provider consistency barriers remain owned by the Memory capability."""

from datetime import UTC, datetime

import pytest

from agentic_harness.execution.memory import (
    AgentCoreMemoryConsistency,
    InMemoryMemoryStore,
    InMemoryRevisionLedger,
    MemoryAccessDeniedError,
    MemoryConsistencyPolicy,
    MemoryProviderError,
    MemoryPublisher,
    MemoryRecordDraft,
    MemoryValidationError,
    PublicationError,
    PublicationStatus,
)


def _draft() -> MemoryRecordDraft:
    return MemoryRecordDraft(
        request_identifier="replaced",
        namespace="/tenant/facts",
        content="verified",
        timestamp=datetime(2026, 9, 27, tzinfo=UTC),
    )


def test_agentcore_consistency_confirms_visibility_and_absence() -> None:
    store = InMemoryMemoryStore()
    result = store.create_records((_draft(),))
    record_id = result.successful[0].record_id
    barrier = AgentCoreMemoryConsistency(
        store,
        policy=MemoryConsistencyPolicy(absence_confirmations=1, delay_seconds=0),
    )

    assert barrier.wait_visible(record_id, namespace="/tenant/facts").confirmed
    assert barrier.delete_and_confirm_absent(
        record_id,
        namespace="/tenant/facts",
    ).confirmed


class _DeleteFailureStore(InMemoryMemoryStore):
    def __init__(self, failures: list[MemoryProviderError]) -> None:
        super().__init__()
        self.failures = failures
        self.delete_calls = 0
        self.get_calls = 0
        self.list_calls = 0

    def delete_record(self, record_id: str, *, namespace: str | None = None) -> bool:
        self.delete_calls += 1
        if self.failures:
            raise self.failures.pop(0)
        return super().delete_record(record_id, namespace=namespace)

    def get_record(self, record_id: str, *, namespace: str | None = None):
        self.get_calls += 1
        return super().get_record(record_id, namespace=namespace)

    def list_records(self, **kwargs):
        self.list_calls += 1
        return super().list_records(**kwargs)


@pytest.mark.parametrize(
    "failure",
    [
        MemoryValidationError(
            "eventual consistency",
            operation="delete_memory_record",
            code="ValidationException",
        ),
        MemoryValidationError(
            "eventual consistency",
            operation="delete_memory_record",
            code="BadRequestException",
        ),
        MemoryProviderError(
            "throttled",
            operation="delete_memory_record",
            code="ThrottlingException",
        ),
        MemoryProviderError(
            "service unavailable",
            operation="delete_memory_record",
            code="ServiceUnavailableException",
        ),
        MemoryProviderError(
            "retryable provider failure",
            operation="delete_memory_record",
            retryable=True,
        ),
    ],
)
def test_delete_retries_transient_failures_before_polling_absence(
    failure: MemoryProviderError,
) -> None:
    store = _DeleteFailureStore([failure])
    record_id = store.create_records((_draft(),)).successful[0].record_id
    sleeps: list[float] = []
    barrier = AgentCoreMemoryConsistency(
        store,
        policy=MemoryConsistencyPolicy(
            deletion_attempts=2,
            absence_attempts=1,
            absence_confirmations=1,
            delay_seconds=0.25,
        ),
        sleep=sleeps.append,
    )

    result = barrier.delete_and_confirm_absent(
        record_id,
        namespace="/tenant/facts",
    )

    assert result.confirmed
    assert store.delete_calls == 2
    assert store.list_calls == 0
    assert store.get_calls == 1
    assert sleeps == [0.25]


@pytest.mark.parametrize(
    "failure",
    [
        MemoryAccessDeniedError(
            "denied",
            operation="delete_memory_record",
            code="AccessDeniedException",
            retryable=True,
        ),
        MemoryProviderError(
            "denied by custom adapter",
            operation="delete_memory_record",
            code="UnauthorizedException",
            retryable=True,
        ),
        MemoryValidationError(
            "invalid namespace",
            operation="delete_memory_record",
            code="InvalidInputException",
        ),
        MemoryProviderError(
            "invalid parameter from custom adapter",
            operation="delete_memory_record",
            code="InvalidParameterException",
            retryable=True,
        ),
        MemoryValidationError(
            "permanent validation",
            operation="list_memory_records",
            code="ValidationException",
        ),
    ],
)
def test_delete_does_not_retry_authorization_or_permanent_validation(
    failure: MemoryProviderError,
) -> None:
    store = _DeleteFailureStore([failure])
    sleeps: list[float] = []
    barrier = AgentCoreMemoryConsistency(
        store,
        policy=MemoryConsistencyPolicy(deletion_attempts=3, delay_seconds=0.25),
        sleep=sleeps.append,
    )

    with pytest.raises(type(failure)):
        barrier.delete_and_confirm_absent(
            "record-1",
            namespace="/tenant/facts",
        )

    assert store.delete_calls == 1
    assert store.list_calls == 0
    assert store.get_calls == 0
    assert sleeps == []


def test_delete_exhausts_policy_budget_before_absence_polling() -> None:
    failures = [
        MemoryProviderError(
            "throttled",
            operation="delete_memory_record",
            code="ThrottlingException",
        )
        for _ in range(3)
    ]
    store = _DeleteFailureStore(failures)
    sleeps: list[float] = []
    barrier = AgentCoreMemoryConsistency(
        store,
        policy=MemoryConsistencyPolicy(deletion_attempts=3, delay_seconds=0.1),
        sleep=sleeps.append,
    )

    with pytest.raises(MemoryProviderError, match="throttled"):
        barrier.delete_and_confirm_absent(
            "record-1",
            namespace="/tenant/facts",
        )

    assert store.delete_calls == 3
    assert store.list_calls == 0
    assert store.get_calls == 0
    assert sleeps == [0.1, 0.1]


def test_consistency_policy_requires_positive_delete_retry_budget() -> None:
    with pytest.raises(ValueError, match="attempts must be positive"):
        MemoryConsistencyPolicy(deletion_attempts=0)


@pytest.mark.parametrize("confirmations", [0, 4])
def test_consistency_policy_bounds_stable_absence_confirmations(confirmations: int) -> None:
    with pytest.raises(ValueError, match="absence confirmations"):
        MemoryConsistencyPolicy(
            absence_attempts=3,
            absence_confirmations=confirmations,
        )


def test_delete_reasserts_after_record_reappears_and_requires_stable_absence() -> None:
    class ReappearingStore(InMemoryMemoryStore):
        def __init__(self) -> None:
            super().__init__()
            self.delete_calls = 0
            self.observations = 0
            self.deleted_record = None

        def delete_record(self, record_id: str, *, namespace: str | None = None) -> bool:
            self.delete_calls += 1
            self.deleted_record = self._records.get(record_id)
            return super().delete_record(record_id, namespace=namespace)

        def get_record(self, record_id: str, *, namespace: str | None = None):
            self.observations += 1
            if self.observations == 2 and self.deleted_record is not None:
                self._records[self.deleted_record.record_id] = self.deleted_record
            return super().get_record(record_id, namespace=namespace)

    store = ReappearingStore()
    record_id = store.create_records((_draft(),)).successful[0].record_id
    barrier = AgentCoreMemoryConsistency(
        store,
        policy=MemoryConsistencyPolicy(
            deletion_attempts=3,
            absence_attempts=6,
            absence_confirmations=3,
            delay_seconds=0,
        ),
    )

    result = barrier.delete_and_confirm_absent(
        record_id,
        namespace="/tenant/facts",
    )

    assert result.confirmed
    assert result.attempts == 5
    assert store.delete_calls == 2
    assert store.get_record(record_id, namespace="/tenant/facts") is None


def test_exact_absence_is_authoritative_when_namespace_list_lags() -> None:
    class StaleListStore(InMemoryMemoryStore):
        def __init__(self) -> None:
            super().__init__()
            self.deleted_record = None

        def delete_record(self, record_id: str, *, namespace: str | None = None) -> bool:
            self.deleted_record = self._records.get(record_id) or self.deleted_record
            return super().delete_record(record_id, namespace=namespace)

        def list_records(self, **kwargs):
            page = super().list_records(**kwargs)
            if self.deleted_record is None:
                return page
            return page.model_copy(update={"records": (self.deleted_record,)})

    store = StaleListStore()
    record_id = store.create_records((_draft(),)).successful[0].record_id
    barrier = AgentCoreMemoryConsistency(
        store,
        policy=MemoryConsistencyPolicy(
            absence_attempts=3,
            absence_confirmations=2,
            delay_seconds=0,
        ),
    )

    result = barrier.delete_and_confirm_absent(
        record_id,
        namespace="/tenant/facts",
    )

    assert result.confirmed
    assert result.attempts == 2
    assert store.list_records(namespace="/tenant/facts").records


def test_list_absence_can_be_required_for_namespace_reuse() -> None:
    class StaleListStore(InMemoryMemoryStore):
        def __init__(self) -> None:
            super().__init__()
            self.deleted_record = None

        def delete_record(self, record_id: str, *, namespace: str | None = None) -> bool:
            self.deleted_record = self._records.get(record_id) or self.deleted_record
            return super().delete_record(record_id, namespace=namespace)

        def list_records(self, **kwargs):
            page = super().list_records(**kwargs)
            if self.deleted_record is None:
                return page
            return page.model_copy(update={"records": (self.deleted_record,)})

    store = StaleListStore()
    record_id = store.create_records((_draft(),)).successful[0].record_id
    barrier = AgentCoreMemoryConsistency(
        store,
        policy=MemoryConsistencyPolicy(
            absence_attempts=3,
            absence_confirmations=2,
            require_list_absence=True,
            delay_seconds=0,
        ),
    )

    result = barrier.delete_and_confirm_absent(
        record_id,
        namespace="/tenant/facts",
    )

    assert result.confirmed is False
    assert result.attempts == 3


def test_publisher_does_not_confirm_before_provider_visibility() -> None:
    class NeverVisible:
        def wait_visible(self, record_id, *, namespace):
            del record_id, namespace
            return type("Result", (), {"confirmed": False, "attempts": 2})()

        def delete_and_confirm_absent(self, record_id, *, namespace):
            del record_id, namespace
            return type("Result", (), {"confirmed": True, "attempts": 1})()

    ledger = InMemoryRevisionLedger()
    publisher = MemoryPublisher(
        InMemoryMemoryStore(),
        ledger,
        consistency=NeverVisible(),
    )

    with pytest.raises(PublicationError, match="became visible"):
        publisher.publish("fact-1", 1, _draft())
    assert ledger.get("fact-1", 1).status is PublicationStatus.FAILED


def test_publisher_delegates_delete_retry_authority_to_consistency_barrier() -> None:
    class RetryOwningBarrier:
        delete_calls = 0

        def wait_visible(self, record_id, *, namespace):
            del record_id, namespace
            return type("Result", (), {"confirmed": True, "attempts": 1})()

        def delete_and_confirm_absent(self, record_id, *, namespace):
            del record_id, namespace
            self.delete_calls += 1
            return type("Result", (), {"confirmed": True, "attempts": 3})()

    consistency = RetryOwningBarrier()
    publisher = MemoryPublisher(
        InMemoryMemoryStore(),
        InMemoryRevisionLedger(),
        consistency=consistency,
        delete_retry_attempts=9,
        delete_retry_delay_seconds=0,
    )
    publisher.publish("fact-1", 1, _draft())

    invalidated = publisher.invalidate("fact-1", 1)

    assert invalidated.status is PublicationStatus.INVALIDATED
    assert consistency.delete_calls == 1
