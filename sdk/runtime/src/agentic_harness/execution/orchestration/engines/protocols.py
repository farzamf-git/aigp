"""Execution-engine and host-work protocols."""

from __future__ import annotations

from typing import Protocol, runtime_checkable


@runtime_checkable
class PhaseRunner(Protocol):
    async def run_step(self, step_id: str) -> None: ...


@runtime_checkable
class SkipPredicate(Protocol):
    def should_skip(self, step_id: str) -> bool: ...


@runtime_checkable
class Planner(Protocol):
    def plan_next_step(self, record: object, done: set[str]) -> str | None: ...


class NullSkipPredicate:
    def should_skip(self, step_id: str) -> bool:
        del step_id
        return False
