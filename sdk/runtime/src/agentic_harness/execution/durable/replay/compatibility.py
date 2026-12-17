"""Explicit compatibility adapters for the pre-refactor public API."""

from __future__ import annotations

from collections.abc import Sequence
from dataclasses import dataclass

from agentic_harness.execution.durable.contracts import ReuseKind, StepOutcome
from agentic_harness.execution.durable.integrations import StepRunner


@dataclass(frozen=True, slots=True)
class SequenceTransitionProvider:
    """Legacy adapter only; new consumers inject Orchestration transitions."""

    steps: tuple[str, ...]

    def __init__(self, steps: Sequence[str]) -> None:
        object.__setattr__(self, "steps", tuple(steps))

    def next_step(
        self,
        execution_id: str,
        completed_steps: frozenset[str],
    ) -> str | None:
        del execution_id
        return next(
            (step for step in self.steps if step not in completed_steps),
            None,
        )


class PermitAllAuthorityGate:
    """Standalone/local authority adapter; production profiles reject it."""

    def before_start(self, execution_id: str) -> None:
        del execution_id

    def before_step(self, execution_id: str, step_id: str, attempt: int) -> None:
        del execution_id, step_id, attempt

    def before_reuse(
        self,
        execution_id: str,
        step_id: str,
        reuse_kind: ReuseKind,
    ) -> None:
        del execution_id, step_id, reuse_kind

    def before_completion(self, execution_id: str) -> None:
        del execution_id


class LegacyRunnerAdapter:
    """Adapt the established two-argument runner to modern result contracts."""

    def __init__(self, runner: StepRunner) -> None:
        self._runner = runner

    async def run_step(
        self,
        execution_id: str,
        step_id: str,
        attempt: int,
    ) -> StepOutcome:
        del attempt
        await self._runner.run_step(execution_id, step_id)
        return StepOutcome()


__all__ = [
    "LegacyRunnerAdapter",
    "PermitAllAuthorityGate",
    "SequenceTransitionProvider",
]
