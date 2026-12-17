"""agentic_harness.execution.durable: the in-process checkpoint-and-replay engine (+ optional codec).

The engine drives a :class:`StepRunner` over an ordered step sequence, durably
checkpointing each step through a :class:`CheckpointStore` so a re-invocation
resumes from the last completed step, with a per-run retry budget → dead-letter.
These tests exercise that pattern with tiny in-memory fakes (no Temporal server,
no external state) and inject a fake instrumentation to assert the span/events.

The AES-GCM codec round-trip lives at the bottom, guarded by ``importorskip`` for
the optional ``temporal`` extra (``temporalio`` + ``cryptography``); it skips
cleanly when the extra is not installed while the engine tests still run.
"""

from __future__ import annotations

import os
from contextlib import contextmanager

import pytest

from agentic_harness.execution.durable import (
    CheckpointStore,
    DeadLetteredError,
    DurableEngine,
    StepRunner,
)


class _FakeStore:
    """In-memory :class:`CheckpointStore`: run_id -> completed/attempts/dead_letter.

    ``skip`` is the set of steps :meth:`should_skip` returns True for.
    """

    def __init__(self, *, completed: set[str] | None = None, skip: set[str] | None = None) -> None:
        self.runs: dict[str, dict] = {}
        self._seed_completed = set(completed or set())
        self._skip = set(skip or set())

    def _run(self, run_id: str) -> dict:
        return self.runs.setdefault(
            run_id,
            {"completed": set(self._seed_completed), "attempts": 0, "dead_letter": None},
        )

    def completed_steps(self, run_id: str) -> set[str]:
        return set(self._run(run_id)["completed"])

    def checkpoint(self, run_id: str, step: str) -> None:
        self._run(run_id)["completed"].add(step)

    def record_attempt(self, run_id: str, step: str, error: str) -> int:
        run = self._run(run_id)
        run["attempts"] += 1
        return run["attempts"]

    def mark_dead_letter(self, run_id: str, step: str, reason: str) -> None:
        self._run(run_id)["dead_letter"] = reason

    def should_skip(self, run_id: str, step: str) -> bool:
        return step in self._skip


class _FakeRunner:
    """Programmable :class:`StepRunner`: records calls, raises for ``fail`` steps."""

    def __init__(self, *, fail: set[str] | None = None) -> None:
        self.calls: list[str] = []
        self._fail = set(fail or set())

    async def run_step(self, run_id: str, step: str) -> None:
        self.calls.append(step)
        if step in self._fail:
            raise RuntimeError(f"boom:{step}")


class _RecordingInstrumentation:
    """Fake observability seam: a ``span`` context manager + an ``event`` recorder."""

    def __init__(self) -> None:
        self.spans: list[tuple[str, dict]] = []
        self.events: list[tuple[str, dict]] = []

    @contextmanager
    def span(self, name, attributes=None):
        self.spans.append((name, dict(attributes or {})))
        yield

    def event(self, name, attributes=None):
        self.events.append((name, dict(attributes or {})))


STEPS = ["extract", "classify", "decide", "output"]


class TestProtocolConformance:
    def test_fakes_satisfy_runtime_checkable_protocols(self):
        # The engine's seams are runtime_checkable Protocols; the fakes conform.
        assert isinstance(_FakeStore(), CheckpointStore)
        assert isinstance(_FakeRunner(), StepRunner)


class TestHappyPath:
    async def test_runs_all_steps_in_order_and_checkpoints_each(self):
        runner = _FakeRunner()
        store = _FakeStore()
        engine = DurableEngine(runner, store, STEPS)

        await engine.run("r1")

        # Every step ran exactly once, in order …
        assert runner.calls == STEPS
        # … and each is checkpointed as completed.
        assert store.completed_steps("r1") == set(STEPS)
        assert store.runs["r1"]["dead_letter"] is None


class TestResume:
    async def test_only_remaining_steps_run_when_prefix_completed(self):
        # Pre-seed the first two steps as already done: resume from the third.
        runner = _FakeRunner()
        store = _FakeStore(completed={"extract", "classify"})
        engine = DurableEngine(runner, store, STEPS)

        await engine.run("r1")

        assert runner.calls == ["decide", "output"]
        assert store.completed_steps("r1") == set(STEPS)

    async def test_resume_false_reruns_every_step(self):
        # resume=False ignores persisted checkpoints and re-runs from the top.
        runner = _FakeRunner()
        store = _FakeStore(completed={"extract", "classify"})
        engine = DurableEngine(runner, store, STEPS, resume=False)

        await engine.run("r1")

        assert runner.calls == STEPS


class TestShouldSkip:
    async def test_skipped_step_is_checkpointed_but_not_run(self):
        runner = _FakeRunner()
        store = _FakeStore(skip={"output"})
        engine = DurableEngine(runner, store, STEPS)

        await engine.run("r1")

        # 'output' is checkpointed as done …
        assert "output" in store.completed_steps("r1")
        assert store.completed_steps("r1") == set(STEPS)
        # … but the runner was never asked to run it.
        assert runner.calls == ["extract", "classify", "decide"]


class TestRetryBudgetDeadLetter:
    async def test_budget_remaining_reraises_then_budget_hit_marks_dead_letter(self):
        # A step that always raises, budget of 2. Attempts accumulate across
        # run() calls via record_attempt on the shared store.
        runner = _FakeRunner(fail={"classify"})
        store = _FakeStore()
        engine = DurableEngine(runner, store, STEPS, max_attempts=2)

        # 1st invocation: attempt 1 of 2 -> budget remains -> re-raises.
        with pytest.raises(RuntimeError, match="boom:classify"):
            await engine.run("r1")
        assert store.runs["r1"]["attempts"] == 1
        assert store.runs["r1"]["dead_letter"] is None

        # 2nd invocation: attempt 2 of 2 -> budget hit -> mark dead-letter and
        # return without raising (default raise_on_dead_letter=False).
        await engine.run("r1")
        assert store.runs["r1"]["attempts"] == 2
        assert store.runs["r1"]["dead_letter"] is not None
        assert "classify" in store.runs["r1"]["dead_letter"]

        # The run stopped at the failing step: earlier step checkpointed, later
        # steps never ran.
        assert store.completed_steps("r1") == {"extract"}
        assert "decide" not in runner.calls
        assert "output" not in runner.calls

    async def test_raise_on_dead_letter_raises_at_budget(self):
        runner = _FakeRunner(fail={"extract"})
        store = _FakeStore()
        engine = DurableEngine(runner, store, STEPS, max_attempts=2, raise_on_dead_letter=True)

        # 1st invocation still just re-raises the underlying error (budget remains).
        with pytest.raises(RuntimeError, match="boom:extract"):
            await engine.run("r1")
        assert store.runs["r1"]["dead_letter"] is None

        # 2nd invocation hits the budget -> DeadLetteredError, and it is marked.
        with pytest.raises(DeadLetteredError) as exc_info:
            await engine.run("r1")
        assert exc_info.value.step == "extract"
        assert store.runs["r1"]["dead_letter"] is not None


class TestObservabilityInjection:
    async def test_injected_instrumentation_emits_run_span_and_events(self):
        runner = _FakeRunner()
        store = _FakeStore()
        inst = _RecordingInstrumentation()
        engine = DurableEngine(runner, store, STEPS, instrumentation=inst)

        await engine.run("r1")

        # A single run span wraps the whole run.
        span_names = [name for name, _ in inst.spans]
        assert span_names == ["durable_run"]
        assert inst.spans[0][1]["run_id"] == "r1"

        event_names = [name for name, _ in inst.events]
        assert event_names[0] == "durable_run_start"
        assert event_names[-1] == "durable_run_complete"
        # One completion event per step.
        assert event_names.count("durable_step_complete") == len(STEPS)

    async def test_instrumentation_none_still_runs(self):
        # Default (no injected seam): must not crash even if agentic_harness.shared.observability
        # is unavailable — the engine falls back to a nullcontext span.
        runner = _FakeRunner()
        store = _FakeStore()
        engine = DurableEngine(runner, store, STEPS, instrumentation=None)

        await engine.run("r1")

        assert store.completed_steps("r1") == set(STEPS)


class TestEncryptionCodec:
    """AES-256-GCM codec round-trip — needs the optional ``temporal`` extra."""

    async def test_encode_decode_round_trip_and_markers(self):
        pytest.importorskip("temporalio")
        pytest.importorskip("cryptography")

        from temporalio.api.common.v1 import Payload

        from agentic_harness.execution.durable.temporal import EncryptionCodec

        codec = EncryptionCodec(os.urandom(32))
        originals = [
            Payload(metadata={"encoding": b"json/plain"}, data=b"hello world"),
            Payload(metadata={"encoding": b"json/plain"}, data=b"second payload"),
        ]

        encoded = await codec.encode(list(originals))
        # Encoded payloads carry the codec's marker and differ from plaintext.
        assert all(p.metadata.get("encoding") == b"binary/encrypted" for p in encoded)
        assert [p.data for p in encoded] != [p.data for p in originals]

        decoded = await codec.decode(encoded)
        # Round-trip: decoded payloads equal the originals.
        assert list(decoded) == list(originals)

    async def test_fresh_nonce_makes_two_encodes_differ(self):
        pytest.importorskip("temporalio")
        pytest.importorskip("cryptography")

        from temporalio.api.common.v1 import Payload

        from agentic_harness.execution.durable.temporal import EncryptionCodec

        codec = EncryptionCodec(os.urandom(32))
        payload = Payload(metadata={"encoding": b"json/plain"}, data=b"same input")

        first = await codec.encode([payload])
        second = await codec.encode([payload])
        # A fresh 96-bit nonce per encode -> ciphertext differs each time.
        assert first[0].data != second[0].data

    async def test_decode_passes_through_unmarked_payload_unchanged(self):
        pytest.importorskip("temporalio")
        pytest.importorskip("cryptography")

        from temporalio.api.common.v1 import Payload

        from agentic_harness.execution.durable.temporal import EncryptionCodec

        codec = EncryptionCodec(os.urandom(32))
        # No 'binary/encrypted' marker -> not ours -> passed through untouched.
        foreign = Payload(metadata={"encoding": b"json/plain"}, data=b"not ours")

        decoded = await codec.decode([foreign])

        assert list(decoded) == [foreign]
