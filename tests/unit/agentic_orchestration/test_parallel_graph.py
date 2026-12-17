"""Dependency waves fan out concurrently and fan in deterministically."""

import asyncio

import pytest

from agentic_harness.execution.orchestration import (
    DependencyGraph,
    DependencyStep,
    ParallelGraphExecutor,
)


class _Runner:
    def __init__(self):
        self.started = []
        self.release = asyncio.Event()

    async def run_step(self, step_id):
        self.started.append(step_id)
        if step_id in {"credit", "banking"}:
            await self.release.wait()


async def test_independent_steps_start_in_same_wave() -> None:
    runner = _Runner()
    graph = DependencyGraph(
        (
            DependencyStep("extract", "extract"),
            DependencyStep("credit", "credit", depends_on=("extract",)),
            DependencyStep("banking", "banking", depends_on=("extract",)),
            DependencyStep("assess", "assess", depends_on=("credit", "banking")),
            DependencyStep("quality", "quality", depends_on=("assess",), terminal=True),
        )
    )
    task = asyncio.create_task(ParallelGraphExecutor(graph, runner).run())
    for _ in range(20):
        if {"credit", "banking"}.issubset(runner.started):
            break
        await asyncio.sleep(0)
    assert {"credit", "banking"}.issubset(runner.started)
    assert "assess" not in runner.started
    runner.release.set()
    outcome = await task
    assert outcome.completed == ("extract", "credit", "banking", "assess", "quality")


def test_graph_rejects_cycles() -> None:
    with pytest.raises(ValueError, match="cycle"):
        DependencyGraph(
            (
                DependencyStep("a", "a", depends_on=("b",)),
                DependencyStep("b", "b", depends_on=("a",)),
            )
        )


async def test_complete_wave_is_authorized_before_work_starts() -> None:
    runner = _Runner()
    graph = DependencyGraph(
        (
            DependencyStep("credit", "credit"),
            DependencyStep("banking", "banking"),
        )
    )

    def authorize(step_id, _context):
        if step_id == "banking":
            raise PermissionError("denied")

    with pytest.raises(PermissionError):
        await ParallelGraphExecutor(graph, runner, authorize_step=authorize).run()
    assert runner.started == []
