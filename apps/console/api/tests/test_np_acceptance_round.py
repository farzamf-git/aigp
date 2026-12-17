"""np_acceptance.run_round on a fake clock: read-only checks overlap, checks that change state overlap nothing, lines
print in CHECKS order and a read-only FAIL still fails the run (no network, no AWS)."""
import importlib.util
import sys
import threading
from datetime import UTC, datetime
from pathlib import Path

ROOT = Path(__file__).resolve().parents[4]
spec = importlib.util.spec_from_file_location("np_acceptance", ROOT / "apps/console/infra/tools/np_acceptance.py")
np = importlib.util.module_from_spec(spec)
sys.modules[spec.name] = np
spec.loader.exec_module(np)
CONFIG = np.runner.load_config("np")
READ_ONLY = [name for name, check in np.CHECKS.items() if check.read_only]


class TickClock:
    """A logical clock: every start and end of a check is one tick, so intervals compare without wall time."""

    def __init__(self):
        self.ticks, self.lock = 0, threading.Lock()

    def tick(self) -> int:
        """Advance the shared clock by one tick and return it."""
        with self.lock:
            self.ticks += 1
            return self.ticks


def context(parallel_reads: int) -> np.Context:
    """An np acceptance context with the given parallel read count."""
    config = {**CONFIG, "np_acceptance": {**CONFIG["np_acceptance"], "parallel_reads": parallel_reads}}
    return np.Context(session=None, config=config, live=None, console=None, clock=None, identity={}, run="run-1")


def fake_run(clock: TickClock, results: dict, barrier: threading.Barrier | None = None):
    """A check runner that records each check's tick span and returns its configured result."""
    spans, active, lock = {}, [], threading.Lock()

    def run(ctx, name):
        with lock:
            if not np.CHECKS[name].read_only:
                assert not active, f"{name} started beside {active}"
            active.append(name)
            spans[name] = [clock.tick(), None]
        assert ctx.calls == []
        if barrier and np.CHECKS[name].read_only:
            barrier.wait(timeout=10)  # every read-only check is running at once, or this times out
        with lock:
            active.remove(name)
            spans[name][1] = clock.tick()
        return {"result": results.get(name, "PASS"), "summary": f"{name} done"}
    return run, spans


def overlap(a, b) -> bool:
    """Whether two tick spans overlap."""
    return a[0] < b[1] and b[0] < a[1]


def test_read_only_checks_overlap_others_never_and_the_order_and_a_read_only_fail_hold():
    assert READ_ONLY == ["direct-bedrock", "memory", "kms", "registry-gate"]
    clock, lines = TickClock(), []
    run, spans = fake_run(clock, {"kms": "FAIL"}, threading.Barrier(len(READ_ONLY)))
    code = np.run_round(context(len(READ_ONLY)), np.round_plan("promotion"), run=run, out=lines.append)
    assert code == 1  # the read-only kms FAIL fails the run
    assert [line.split()[1].rstrip(":") for line in lines] == list(np.CHECKS)
    assert lines[list(np.CHECKS).index("kms")] == "FAIL kms: kms done"
    for name, span in spans.items():
        for other, other_span in spans.items():
            if other != name and not (np.CHECKS[name].read_only and np.CHECKS[other].read_only):
                assert not overlap(span, other_span), (name, other)
    assert all(overlap(spans[a], spans[b]) for a in READ_ONLY for b in READ_ONLY if a != b)
    assert all(spans[name][0] > max(end for other, (_, end) in spans.items() if not np.CHECKS[other].read_only)
               for name in READ_ONLY)  # the pool runs after every check that changes state


def test_the_pool_holds_the_cap_and_not_applicable_lines_keep_their_place():
    lines, peak, active, lock, pair = [], [0], [0], threading.Lock(), threading.Barrier(2)

    def run(ctx, name):
        with lock:
            active[0] += 1
            peak[0] = max(peak[0], active[0])
        pair.wait(timeout=10)  # two at once, or this times out
        with lock:
            active[0] -= 1
        return {"result": "PASS", "summary": "ok"}
    plan = {name: None if np.CHECKS[name].read_only else np.outcome("NOT_APPLICABLE", "skipped")
            for name in np.CHECKS}
    assert np.run_round(context(2), plan, run=run, out=lines.append) == 0
    assert peak[0] == 2 and [line.split()[1].rstrip(":") for line in lines] == list(np.CHECKS)
    assert lines[0] == "NOT_APPLICABLE try-agent: skipped"


def test_lookup_events_pages_start_at_most_lookup_events_tps_apart():
    class Clock:
        def __init__(self):
            self.at, self.starts = 0.0, []

        def now(self):
            return datetime.fromtimestamp(self.at, UTC)

        def sleep(self, seconds):
            self.at += seconds

    clock = Clock()

    def pages():
        for index in range(3):
            clock.starts.append(clock.at)
            clock.at += 0.1 if index else 0.9  # the first call is slower than the interval, the others faster
            yield {"Events": [index]}
    assert [page["Events"] for page in np.paced(pages(), clock, 0.5)] == [[0], [1], [2]]
    assert [round(b - a, 3) for a, b in zip(clock.starts, clock.starts[1:])] == [0.9, 0.5]
