"""Deadline, disclosure and worker-cap probes with explicitly released read ports."""

from concurrent.futures import FIRST_COMPLETED, ThreadPoolExecutor
from concurrent.futures import wait as real_wait
from datetime import UTC, datetime, timedelta
from threading import Event, Lock
from types import SimpleNamespace

import pytest

from aigp_console_api.onboarding import observations
from aigp_console_api.onboarding.observation_contracts import RuntimeInfrastructureEvidence
from aigp_console_api.onboarding.observations import collect_runtime_observations

DIGEST = "sha256:" + "a" * 64


def binding(name="one", application="application:first"):
    return SimpleNamespace(binding_ref=f"runtime:{name}", application_ref=application,
        environment="environment:test", scope_ref=f"{application}:test", configuration_digest=DIGEST)


def ready(value):
    now = datetime.now(UTC)
    return RuntimeInfrastructureEvidence(
        binding_ref=value.binding_ref, application_ref=value.application_ref,
        environment=value.environment, scope_ref=value.scope_ref, provider="controlled:read",
        observed_at=now, expires_at=now + timedelta(seconds=60), infrastructure_status="ready",
        expected_configuration_digest=DIGEST, observation_digest=DIGEST,
        source="controlled:read", reason_code="native-infrastructure-only")


def collect(port, values, **kwargs):
    first = values[0]
    return collect_runtime_observations(port, values, application_ref=first.application_ref,
        environment=first.environment, scope_ref=first.scope_ref, **kwargs)


def test_global_deadline_returns_partial_evidence_without_waiting_for_a_running_read(monkeypatch):
    blocked, quick = binding("blocked"), binding("quick")
    release, started, finished = Event(), Event(), Event()

    class Port:
        def observe(self, **coordinates):
            if coordinates["binding_ref"] == blocked.binding_ref:
                started.set()
                try:
                    release.wait()
                    return ready(blocked)
                finally:
                    finished.set()
            return ready(quick)

    timeouts = []

    def deadline_wait(futures, timeout):
        # Fake clock: the deadline arrives once the quick read is done and the
        # blocked read is running; collection must then return without joining it.
        timeouts.append(timeout)
        assert started.wait(5)
        real_wait(futures, timeout=5, return_when=FIRST_COMPLETED)
        return real_wait(futures, timeout=0)

    monkeypatch.setattr(observations, "monotonic", lambda: 0.0)
    monkeypatch.setattr(observations, "wait", deadline_wait)
    try:
        rows = collect(Port(), (blocked, quick), deadline_seconds=0.1)
        assert timeouts == [0.1]
        assert started.is_set() and not finished.is_set()
        assert rows[0].infrastructure_status == rows[0].metric_status == "unavailable"
        assert rows[0].reason_code == "native-runtime-observation-timeout"
        assert rows[0].metrics == () and not rows[0].ordinary_traffic_verified
        assert rows[1].infrastructure_status == "ready" and not rows[1].ordinary_traffic_verified
    finally:
        release.set()
        assert finished.wait(2)


@pytest.mark.parametrize("fault", ["exception", "scope", "binding", "configuration", "future", "ordinary-traffic"])
def test_failed_or_mismatched_ports_never_reflect_foreign_data_or_fake_application_health(fault):
    value = binding()

    class Port:
        def observe(self, **_):
            if fault == "exception":
                raise RuntimeError("provider-private-secret")
            result = ready(value).model_dump(mode="json")
            field, replacement = {
                "scope": ("scope_ref", "scope:private-foreign"),
                "binding": ("binding_ref", "runtime:private-foreign"),
                "configuration": ("expected_configuration_digest", "private-digest"),
                "future": ("observed_at", (datetime.now(UTC) + timedelta(seconds=10)).isoformat()),
                "ordinary-traffic": ("ordinary_traffic_verified", True),
            }[fault]
            result[field] = replacement
            return result

    result, = collect(Port(), (value,))
    assert result.infrastructure_status == "unavailable"
    assert result.reason_code == "native-runtime-observation-unavailable"
    assert result.binding_ref == value.binding_ref and result.scope_ref == value.scope_ref
    assert not result.ordinary_traffic_verified and not result.metrics
    assert "private" not in result.model_dump_json()


def test_foreign_duplicate_and_excess_bindings_are_rejected_before_port_io():
    value = binding()

    class Port:
        def observe(self, **_):
            pytest.fail("Unauthorized or excessive binding reached the read port")

    for values in ((value, binding("foreign", "application:other")), (value, value),
                   tuple(binding(str(index)) for index in range(9))):
        with pytest.raises(ValueError, match="unique exact"):
            collect(Port(), values)
    for deadline in (0, 19, float("inf"), float("nan"), True):
        with pytest.raises(ValueError, match="deadline"):
            collect(Port(), (value,), deadline_seconds=deadline)


def test_concurrent_requests_share_eight_workers_and_cancel_queued_reads_at_the_deadline():
    release, eight_started, all_finished = Event(), Event(), Event()
    lock = Lock()
    first = tuple(binding(f"first-{index}") for index in range(8))
    second = tuple(binding(f"second-{index}", "application:second") for index in range(8))
    active = peak = finished = 0

    class Port:
        def observe(self, **coordinates):
            nonlocal active, peak, finished
            with lock:
                active += 1
                peak = max(peak, active)
                if active == 8:
                    eight_started.set()
            try:
                release.wait()
                return ready(next(value for value in (*first, *second)
                                  if value.binding_ref == coordinates["binding_ref"]))
            finally:
                with lock:
                    active -= 1
                    finished += 1
                    if finished == 8:
                        all_finished.set()

    port = Port()
    try:
        with ThreadPoolExecutor(max_workers=2) as callers:
            a = callers.submit(collect, port, first, deadline_seconds=0.2)
            assert eight_started.wait(2)
            b = callers.submit(collect, port, second, deadline_seconds=0.1)
            rows = (*a.result(timeout=2), *b.result(timeout=2))
        assert peak == 8 and not all_finished.is_set()
        assert len(rows) == 16 and all(row.reason_code == "native-runtime-observation-timeout" for row in rows)
    finally:
        release.set()
        assert all_finished.wait(2)
