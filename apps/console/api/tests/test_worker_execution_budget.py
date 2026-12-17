"""Provider execution budgets use live invocation state and cannot leak."""

import json
from types import SimpleNamespace

import pytest

from aigp_console_api.onboarding import executor, service
from aigp_console_api.providers.aws import reference
from aigp_console_api.state import ConsoleState


def test_remaining_budget_reads_actual_provider_each_time():
    values = iter((180_000, 175_123, 0))
    callback = reference._remaining_execution_seconds(
        SimpleNamespace(get_remaining_time_in_millis=lambda: next(values))
    )
    assert [callback(), callback(), callback()] == [180, 175.123, 0]
    assert reference._remaining_execution_seconds(None) is None
    assert reference._remaining_execution_seconds({"remaining_time_ms": 900_000}) is None


@pytest.mark.parametrize("milliseconds", [-1, True, "180000", 180000.0, None])
def test_invalid_provider_budget_is_not_replaced_by_configured_timeout(milliseconds):
    callback = reference._remaining_execution_seconds(
        SimpleNamespace(get_remaining_time_in_millis=lambda: milliseconds)
    )
    with pytest.raises(ValueError):
        callback()


def test_worker_budget_resets_after_exception_and_between_invocations(monkeypatch):
    monkeypatch.setattr(reference, "state_from_environment", ConsoleState)
    monkeypatch.setattr(reference, "load_extension", lambda _: object())
    monkeypatch.setattr(service, "service_from_environment", lambda _: object())
    observed = []

    class Executor:
        def __init__(self, _):
            pass

        def run(self, scope, operation):
            callback = executor.current_remaining_execution_seconds()
            observed.append(None if callback is None else callback())
            if operation == "operation:fail":
                raise ValueError("controlled failure after observing genuine budget")

    monkeypatch.setattr(executor, "OnboardingExecutor", Executor)
    records = [
        {
            "messageId": str(index),
            "body": json.dumps({
                "detail-type": "aigp.console.onboarding.requested",
                "detail": {"scope_ref": "scope:one", "operation_ref": operation},
            }),
        }
        for index, operation in enumerate(("operation:fail", "operation:next"))
    ]
    values = iter((180_000, 172_000))
    context = SimpleNamespace(get_remaining_time_in_millis=lambda: next(values))
    assert reference.handler({"Records": records}, context) == {
        "batchItemFailures": [{"itemIdentifier": "0"}]
    }
    assert observed == [180, 172]
    assert executor.current_remaining_execution_seconds() is None
    assert reference.handler({"Records": records[1:]}, None) == {"batchItemFailures": []}
    assert observed == [180, 172, None]
    assert executor.current_remaining_execution_seconds() is None
