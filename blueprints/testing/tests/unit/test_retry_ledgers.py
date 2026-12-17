"""Focused tests for shared attempt and budget ceilings."""

import pytest

from agentic_harness_testing.contracts import (
    AttemptDecisionKind,
    FailureClass,
    FailureClassification,
    OperationAttempt,
    ProbeBudget,
    ProbeDefinition,
    ProbeUsage,
    RunnerKind,
    SideEffectClass,
)
from agentic_harness_testing.retry import (
    BudgetExceededError,
    InMemoryAttemptLedger,
    InMemoryBudgetLedger,
    RetryAmplificationError,
    RetryLayerAllocation,
    UnchangedFailureGuard,
    sdk_retry_settings,
)


def _probe(*, budget: ProbeBudget) -> ProbeDefinition:
    return ProbeDefinition(
        probe_id="probe",
        title="Probe",
        owner="testing",
        phase="local",
        runner_kind=RunnerKind.ADAPTER,
        runner_ref="tests:probe",
        budget=budget,
    )


def _failure(
    failure_class: FailureClass,
    *,
    retryable: bool,
    fingerprint: str = "f" * 64,
) -> FailureClassification:
    return FailureClassification(
        failure_class=failure_class,
        retryable=retryable,
        owner="testing",
        fingerprint=fingerprint,
        summary=failure_class.value,
    )


def test_budget_ledger_rejects_prospective_charge_without_mutation() -> None:
    ledger = InMemoryBudgetLedger()
    reservation = ledger.reserve(
        _probe(budget=ProbeBudget(provider_calls=2, retry_events=1, wall_clock_seconds=10))
    )
    ledger.consume(ProbeUsage(provider_calls=1), reservation_id=reservation.reservation_id)

    with pytest.raises(BudgetExceededError, match="provider_calls"):
        ledger.consume(ProbeUsage(provider_calls=2), reservation_id=reservation.reservation_id)

    assert ledger.usage(reservation.reservation_id).provider_calls == 1
    assert ledger.remaining(reservation.reservation_id).provider_calls == 1


def test_budget_ledger_enforces_wall_clock_before_charge() -> None:
    current = [0.0]
    ledger = InMemoryBudgetLedger(clock=lambda: current[0])
    reservation = ledger.reserve(_probe(budget=ProbeBudget(wall_clock_seconds=2)))
    current[0] = 3.0

    with pytest.raises(BudgetExceededError, match="wall-clock"):
        ledger.consume(ProbeUsage(), reservation_id=reservation.reservation_id)


def test_attempt_ledger_allows_only_one_idempotent_transient_retry() -> None:
    ledger = InMemoryAttemptLedger()
    ledger.register("operation")
    initial = OperationAttempt(
        operation_id="operation",
        probe_id="probe",
        attempt_number=1,
        idempotent=True,
        side_effect=SideEffectClass.READ_ONLY,
    )
    assert ledger.authorize(initial).decision is AttemptDecisionKind.ALLOW

    ledger.record_failure(
        "operation",
        _failure(FailureClass.THROTTLING, retryable=True),
    )
    retry = initial.model_copy(update={"attempt_number": 2})
    assert ledger.authorize(retry).decision is AttemptDecisionKind.ALLOW
    assert ledger.authorize(retry) == ledger.authorize(retry)

    third = initial.model_copy(update={"attempt_number": 3})
    assert ledger.authorize(third).decision is AttemptDecisionKind.DENY


@pytest.mark.parametrize(
    ("side_effect", "idempotent", "failure"),
    [
        (SideEffectClass.READ_ONLY, True, _failure(FailureClass.AUTHORIZATION, retryable=False)),
        (SideEffectClass.READ_ONLY, False, _failure(FailureClass.THROTTLING, retryable=True)),
        (SideEffectClass.MODEL, True, _failure(FailureClass.THROTTLING, retryable=True)),
        (SideEffectClass.BUSINESS, True, _failure(FailureClass.THROTTLING, retryable=True)),
    ],
)
def test_attempt_ledger_fails_closed_for_unsafe_retries(
    side_effect: SideEffectClass,
    idempotent: bool,
    failure: FailureClassification,
) -> None:
    ledger = InMemoryAttemptLedger()
    ledger.register("operation")
    ledger.authorize(
        OperationAttempt(
            operation_id="operation",
            probe_id="probe",
            attempt_number=1,
            idempotent=idempotent,
            side_effect=side_effect,
        )
    )
    ledger.record_failure("operation", failure)

    decision = ledger.authorize(
        OperationAttempt(
            operation_id="operation",
            probe_id="probe",
            attempt_number=2,
            idempotent=idempotent,
            side_effect=side_effect,
        )
    )

    assert decision.decision is AttemptDecisionKind.DENY


def test_run_retry_ceiling_is_shared_across_operations() -> None:
    ledger = InMemoryAttemptLedger(run_retry_ceiling=1)
    for operation_id in ("first", "second"):
        ledger.register(operation_id)
        ledger.authorize(
            OperationAttempt(
                operation_id=operation_id,
                probe_id="probe",
                attempt_number=1,
                idempotent=True,
            )
        )
        ledger.record_failure(
            operation_id,
            _failure(FailureClass.TRANSIENT_NETWORK, retryable=True),
        )

    first = ledger.authorize(
        OperationAttempt(
            operation_id="first",
            probe_id="probe",
            attempt_number=2,
            idempotent=True,
        )
    )
    second = ledger.authorize(
        OperationAttempt(
            operation_id="second",
            probe_id="probe",
            attempt_number=2,
            idempotent=True,
        )
    )

    assert first.decision is AttemptDecisionKind.ALLOW
    assert second.decision is AttemptDecisionKind.DENY


def test_attempt_ledger_rejects_retry_before_initial_attempt() -> None:
    ledger = InMemoryAttemptLedger()
    ledger.register("operation")
    ledger.record_failure(
        "operation",
        _failure(FailureClass.TRANSIENT_NETWORK, retryable=True),
    )

    decision = ledger.authorize(
        OperationAttempt(
            operation_id="operation",
            probe_id="probe",
            attempt_number=2,
            idempotent=True,
        )
    )

    assert decision.decision is AttemptDecisionKind.DENY
    assert "initial attempt" in decision.reason


def test_unchanged_failure_guard_requires_changed_evidence() -> None:
    guard = UnchangedFailureGuard()
    values = {
        "failure_fingerprint": "f" * 64,
        "source_fingerprint": "source-a",
        "state_fingerprint": "state-a",
    }
    guard.record("probe", **values)

    assert guard.authorize("probe", **values).decision is AttemptDecisionKind.DENY
    changed = values | {"state_fingerprint": "state-b"}
    assert guard.authorize("probe", **changed).decision is AttemptDecisionKind.ALLOW


def test_retry_layer_allocation_prevents_multiplication_and_sdk_defaults_to_one() -> None:
    RetryLayerAllocation(engine_attempts=2, adapter_attempts=1, sdk_attempts=1)
    assert sdk_retry_settings() == {"max_attempts": 1, "mode": "standard"}

    with pytest.raises(RetryAmplificationError, match="shared total-attempt"):
        RetryLayerAllocation(engine_attempts=2, adapter_attempts=2, sdk_attempts=1)
