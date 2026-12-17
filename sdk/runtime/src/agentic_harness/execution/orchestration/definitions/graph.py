"""Ordered and dependency-aware graph definitions."""

from __future__ import annotations

from collections.abc import Iterable, Sequence

from agentic_harness.execution.orchestration.definitions.step import Step


class PhaseGraph:
    """An ordered graph with deterministic eligibility and optional dependencies."""

    def __init__(self, steps: Sequence[Step]) -> None:
        if not steps:
            raise ValueError("a PhaseGraph requires at least one step")
        ids = [step.id for step in steps]
        if len(ids) != len(set(ids)):
            raise ValueError("PhaseGraph step ids must be unique")
        known = set(ids)
        for step in steps:
            missing = sorted(set(step.depends_on) - known)
            if missing:
                raise ValueError(f"step {step.id!r} has unknown dependencies: {missing}")
        terminals = [step for step in steps if step.terminal]
        if len(terminals) > 1:
            raise ValueError("a PhaseGraph may declare at most one terminal step")
        self._steps = tuple(steps)
        self._by_id = {step.id: step for step in steps}

    @property
    def steps(self) -> tuple[Step, ...]:
        return self._steps

    @property
    def order(self) -> tuple[str, ...]:
        return tuple(step.id for step in self._steps)

    @property
    def terminal_step(self) -> Step | None:
        return next((step for step in self._steps if step.terminal), None)

    def get(self, step_id: str) -> Step | None:
        return self._by_id.get(step_id)

    def eligible(self, record: object, done: Iterable[str]) -> list[Step]:
        """Compatibility eligibility: precondition + no-repeat.

        Execution engines use :meth:`governed_eligible` to additionally enforce
        declared dependencies. Keeping this method stable avoids changing
        planner-vocabulary and inspection callers during the ownership refactor.
        """

        completed = set(done)
        return [
            step for step in self._steps if step.id not in completed and step.precondition(record)
        ]

    def governed_eligible(self, record: object, done: Iterable[str]) -> list[Step]:
        """Execution-safe eligibility including explicit dependencies."""

        completed = set(done)
        return [
            step
            for step in self._steps
            if step.id not in completed
            and step.dependencies_satisfied(completed)
            and step.precondition(record)
        ]

    def next_step(self, done: Iterable[str]) -> str | None:
        completed = set(done)
        return next((step.id for step in self._steps if step.id not in completed), None)

    def remaining(self, done: Iterable[str]) -> list[str]:
        completed = set(done)
        return [step.id for step in self._steps if step.id not in completed]

    def effective_dependencies(self) -> dict[str, tuple[str, ...]]:
        """Dependencies used for topology validation.

        Legacy ordered graphs with no explicit dependencies are interpreted as a
        linear chain. Once any explicit dependency is present, declarations are
        authoritative.
        """

        if any(step.depends_on for step in self._steps):
            return {step.id: step.depends_on for step in self._steps}
        return {
            step.id: (() if index == 0 else (self._steps[index - 1].id,))
            for index, step in enumerate(self._steps)
        }
