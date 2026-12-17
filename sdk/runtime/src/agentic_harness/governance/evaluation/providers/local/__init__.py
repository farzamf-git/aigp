"""Local in-memory evaluation provider."""

from __future__ import annotations

from agentic_harness.governance.evaluation.contracts.models import EvaluationRun
from agentic_harness.governance.evaluation.datasets.memory import InMemoryDataset as InMemoryDataset
from agentic_harness.governance.evaluation.trajectories.memory import (
    InMemoryTrajectories as InMemoryTrajectories,
)

__all__ = ["InMemoryDataset", "InMemoryResultSink", "InMemoryTrajectories"]


class InMemoryResultSink:
    """A result sink retaining completed runs in insertion order."""

    def __init__(self) -> None:
        self.runs: list[EvaluationRun] = []

    def write(self, run: EvaluationRun) -> None:
        self.runs.append(run)
