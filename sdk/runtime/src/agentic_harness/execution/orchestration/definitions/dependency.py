"""Dependency graph definitions for bounded parallel execution."""

from __future__ import annotations

from collections.abc import Iterable, Sequence
from dataclasses import dataclass


@dataclass(frozen=True, slots=True)
class DependencyStep:
    id: str
    description: str
    depends_on: tuple[str, ...] = ()
    terminal: bool = False

    def __post_init__(self) -> None:
        if not self.id:
            raise ValueError("DependencyStep.id must be non-empty")
        if self.id in self.depends_on:
            raise ValueError("a dependency step cannot depend on itself")


class DependencyGraph:
    """Validated acyclic graph used by the local parallel reference engine."""

    def __init__(self, steps: Sequence[DependencyStep]) -> None:
        if not steps:
            raise ValueError("a DependencyGraph requires at least one step")
        ids = [step.id for step in steps]
        if len(ids) != len(set(ids)):
            raise ValueError("DependencyGraph step ids must be unique")
        known = set(ids)
        for step in steps:
            missing = sorted(set(step.depends_on) - known)
            if missing:
                raise ValueError(f"step {step.id!r} has unknown dependencies: {missing}")
        terminals = [step for step in steps if step.terminal]
        if len(terminals) > 1:
            raise ValueError("a DependencyGraph may declare at most one terminal step")
        self._steps = tuple(steps)
        self._by_id = {step.id: step for step in steps}
        self._validate_acyclic()

    @property
    def steps(self) -> tuple[DependencyStep, ...]:
        return self._steps

    @property
    def order(self) -> tuple[str, ...]:
        return tuple(step.id for step in self._steps)

    def ready(self, completed: Iterable[str]) -> tuple[DependencyStep, ...]:
        done = set(completed)
        return tuple(
            step
            for step in self._steps
            if step.id not in done and set(step.depends_on).issubset(done)
        )

    def _validate_acyclic(self) -> None:
        completed: set[str] = set()
        while len(completed) < len(self._steps):
            wave = self.ready(completed)
            if not wave:
                unresolved = sorted(set(self._by_id) - completed)
                raise ValueError(f"DependencyGraph contains a cycle: {unresolved}")
            completed.update(step.id for step in wave)
