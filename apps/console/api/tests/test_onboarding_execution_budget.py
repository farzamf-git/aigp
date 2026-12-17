"""Trusted invocation budget isolation; no deadline is inferred from requests."""

from concurrent.futures import ThreadPoolExecutor
from threading import Barrier

import pytest

from apps.console.api.tests.test_approved_application_onboarding import native_fixture
from aigp_console_api.onboarding.executor import (
    current_remaining_execution_seconds,
    execution_budget,
)


def test_budget_context_nested_none_and_exception_reset_to_previous_callback():
    outer, inner = lambda: 180, lambda: 30
    assert current_remaining_execution_seconds() is None
    with execution_budget(outer):
        assert current_remaining_execution_seconds() is outer
        with execution_budget(None):
            assert current_remaining_execution_seconds() is None
        assert current_remaining_execution_seconds() is outer
        with pytest.raises(RuntimeError):
            with execution_budget(inner):
                assert current_remaining_execution_seconds() is inner
                raise RuntimeError("controlled worker failure")
        assert current_remaining_execution_seconds() is outer
    assert current_remaining_execution_seconds() is None


def test_cached_native_composition_only_sees_the_current_invocation_budget():
    _, _, _, composition, _, bindings, _, _, _ = native_fixture()
    binding = bindings[0]
    entry = composition.entry(binding)
    assert "remaining_execution_seconds" not in composition.context(binding, entry)
    def callback():
        return 179
    with execution_budget(callback):
        context = composition.context(binding, entry, payload={"remaining_execution_seconds": 9999})
        assert context["remaining_execution_seconds"] is callback
        assert context["remaining_execution_seconds"]() == 179
    assert "remaining_execution_seconds" not in composition.context(binding, entry)
    with execution_budget(lambda: 21):
        assert composition.context(binding, entry)["remaining_execution_seconds"]() == 21
    assert "remaining_execution_seconds" not in composition.context(binding, entry)


def test_parallel_invocations_do_not_share_deadline_callbacks():
    barrier = Barrier(2)

    def worker(seconds):
        assert current_remaining_execution_seconds() is None
        with execution_budget(lambda: seconds):
            barrier.wait(timeout=5)
            result = current_remaining_execution_seconds()()
        assert current_remaining_execution_seconds() is None
        return result

    with ThreadPoolExecutor(max_workers=2) as pool:
        assert list(pool.map(worker, (180, 12))) == [180, 12]
    assert current_remaining_execution_seconds() is None


@pytest.mark.parametrize("value", [900, {"seconds": 900}, "900", True])
def test_budget_context_cannot_be_created_from_browser_values(value):
    with pytest.raises(ValueError):
        with execution_budget(value):
            pass
    assert current_remaining_execution_seconds() is None
