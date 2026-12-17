"""Sequential + planned executors: order, terminal gate, skip, fallback, faults."""

import pytest

from agentic_harness.execution.orchestration import (
    DONE,
    PhaseGraph,
    PlannedExecutor,
    SequentialExecutor,
    Step,
)


class _Rec:
    def __init__(self, **kw):
        self.application_data = kw.get("application_data")
        self.decision = kw.get("decision")


def _graph() -> PhaseGraph:
    return PhaseGraph(
        [
            Step("extraction", "extract", precondition=lambda r: True),
            Step(
                "enrichment",
                "enrich",
                precondition=lambda r: getattr(r, "application_data", None) is not None,
            ),
            Step(
                "assessment",
                "assess",
                precondition=lambda r: getattr(r, "application_data", None) is not None,
            ),
            Step(
                "output", "output", precondition=lambda r: getattr(r, "decision", None) is not None
            ),
            Step("quality", "quality", precondition=lambda r: True, terminal=True),
        ]
    )


class RecordingRunner:
    def __init__(self, *, fail_on: str | None = None):
        self.calls: list[str] = []
        self._fail_on = fail_on

    async def run_step(self, step_id: str) -> None:
        if step_id == self._fail_on:
            raise RuntimeError(f"phase {step_id} failed")
        self.calls.append(step_id)


class SkipSet:
    def __init__(self, skip: set[str]):
        self._skip = skip

    def should_skip(self, step_id: str) -> bool:
        return step_id in self._skip


class ScriptedPlanner:
    """Returns queued choices; falls to DONE when exhausted. Records calls."""

    def __init__(self, choices):
        self._it = iter(choices)
        self.calls = 0

    def plan_next_step(self, record, done):
        del record, done
        self.calls += 1
        return next(self._it, DONE)


# --- sequential --------------------------------------------------------------


async def test_sequential_runs_all_in_order_terminal_last():
    runner = RecordingRunner()
    outcome = await SequentialExecutor(_graph(), runner).run()
    assert runner.calls == ["extraction", "enrichment", "assessment", "output", "quality"]
    assert outcome.completed == tuple(runner.calls)
    assert outcome.terminal_reason == "sequential_complete"
    assert outcome.planner_used is False


async def test_sequential_skips_already_done():
    runner = RecordingRunner()
    await SequentialExecutor(_graph(), runner).run(already_done={"extraction", "enrichment"})
    assert runner.calls == ["assessment", "output", "quality"]


async def test_sequential_skip_predicate_short_circuits_output():
    runner = RecordingRunner()
    outcome = await SequentialExecutor(_graph(), runner, skip=SkipSet({"output"})).run()
    # output is treated as run-and-complete without invoking the runner.
    assert "output" not in runner.calls
    assert outcome.ran("output")
    assert runner.calls == ["extraction", "enrichment", "assessment", "quality"]


async def test_sequential_terminal_gate_always_runs_last_even_if_only_step_left():
    runner = RecordingRunner()
    await SequentialExecutor(_graph(), runner).run(
        already_done={"extraction", "enrichment", "assessment", "output"}
    )
    assert runner.calls == ["quality"]


async def test_sequential_runner_error_propagates():
    runner = RecordingRunner(fail_on="assessment")
    with pytest.raises(RuntimeError, match="assessment failed"):
        await SequentialExecutor(_graph(), runner).run()
    # Failed before completing; terminal gate did not run.
    assert runner.calls == ["extraction", "enrichment"]


# --- planned -----------------------------------------------------------------


async def test_planned_runs_choice_then_done_then_terminal():
    runner = RecordingRunner()
    planner = ScriptedPlanner(["extraction", DONE])
    rec = _Rec(application_data=object())
    outcome = await PlannedExecutor(_graph(), runner, planner, max_iterations=10).run(lambda: rec)
    assert runner.calls == ["extraction", "quality"]
    assert outcome.terminal_reason == "planner_done"
    assert outcome.planner_used is True


async def test_planned_quality_always_runs_on_immediate_done():
    runner = RecordingRunner()
    planner = ScriptedPlanner([DONE])
    outcome = await PlannedExecutor(_graph(), runner, planner, max_iterations=10).run(
        lambda: _Rec(application_data=object())
    )
    assert runner.calls == ["quality"]
    assert outcome.terminal_reason == "planner_done"


async def test_planned_none_falls_back_to_sequential_remainder():
    runner = RecordingRunner()

    class NonePlanner:
        def plan_next_step(self, record, done):
            return None

    outcome = await PlannedExecutor(_graph(), runner, NonePlanner(), max_iterations=10).run(
        lambda: _Rec(application_data=object())
    )
    assert runner.calls == ["extraction", "enrichment", "assessment", "output", "quality"]
    assert outcome.terminal_reason == "planner_fallback"


async def test_planned_fallback_preserves_already_run():
    runner = RecordingRunner()
    # First planner call runs extraction; second returns None -> fallback runs the
    # remainder without re-running extraction.
    seq = iter(["extraction", None])

    class Seq:
        def plan_next_step(self, record, done):
            return next(seq)

    await PlannedExecutor(_graph(), runner, Seq(), max_iterations=10).run(
        lambda: _Rec(application_data=object(), decision=object())
    )
    assert runner.calls == ["extraction", "enrichment", "assessment", "output", "quality"]
    assert runner.calls.count("extraction") == 1


async def test_planned_max_iterations_then_terminal():
    runner = RecordingRunner()
    # Planner keeps picking eligible steps; cap at 2 planned steps then quality.
    planner = ScriptedPlanner(["extraction", "enrichment", "assessment", "output"])
    outcome = await PlannedExecutor(_graph(), runner, planner, max_iterations=2).run(
        lambda: _Rec(application_data=object(), decision=object())
    )
    assert outcome.terminal_reason == "max_iterations"
    assert runner.calls[-1] == "quality"
    assert len([c for c in runner.calls if c != "quality"]) == 2


async def test_planned_no_eligible_steps_breaks_then_terminal():
    runner = RecordingRunner()
    # Empty record: only extraction is eligible; after it, nothing non-terminal
    # is eligible (no application_data), so the loop breaks -> quality.
    planner = ScriptedPlanner(["extraction"])
    outcome = await PlannedExecutor(_graph(), runner, planner, max_iterations=10).run(
        lambda: _Rec()
    )
    assert runner.calls == ["extraction", "quality"]
    assert outcome.terminal_reason == "no_eligible_steps"


async def test_planned_never_offers_terminal_step_to_planner():
    seen_done: list[set] = []

    class SpyPlanner:
        def plan_next_step(self, record, done):
            seen_done.append(set(done))
            return DONE

    await PlannedExecutor(_graph(), RecordingRunner(), SpyPlanner(), max_iterations=10).run(
        lambda: _Rec(application_data=object())
    )
    # The terminal step id is blocked from the planner's view (marked done).
    assert "quality" in seen_done[0]


async def test_planned_rejects_bad_max_iterations():
    with pytest.raises(ValueError, match="max_iterations"):
        PlannedExecutor(_graph(), RecordingRunner(), ScriptedPlanner([]), max_iterations=0)


async def test_planned_record_missing_stops():
    runner = RecordingRunner()
    outcome = await PlannedExecutor(_graph(), runner, ScriptedPlanner([]), max_iterations=5).run(
        lambda: None
    )
    # No record -> loop stops immediately; terminal still runs.
    assert runner.calls == ["quality"]
    assert outcome.terminal_reason == "record_missing"


@pytest.mark.parametrize("choice", ["not-in-graph", "quality", "output"])
async def test_planned_invalid_choice_never_executes_and_falls_back(choice):
    runner = RecordingRunner()
    outcome = await PlannedExecutor(
        _graph(),
        runner,
        ScriptedPlanner([choice]),
        max_iterations=5,
    ).run(lambda: _Rec())

    # The invalid choice is not dispatched immediately. Fixed-order fallback
    # still runs legitimate phases, including output and the terminal quality
    # gate, in their canonical positions.
    assert runner.calls[0] == "extraction"
    assert runner.calls == ["extraction", "enrichment", "assessment", "output", "quality"]
    assert outcome.terminal_reason == "planner_invalid_choice_fallback"


async def test_planned_resume_does_not_repeat_completed_steps():
    runner = RecordingRunner()
    outcome = await PlannedExecutor(
        _graph(),
        runner,
        ScriptedPlanner(["assessment", DONE]),
        max_iterations=5,
    ).run(
        lambda: _Rec(application_data=object()),
        already_done={"extraction", "enrichment"},
    )

    assert runner.calls == ["assessment", "quality"]
    assert outcome.completed == ("assessment", "quality")
