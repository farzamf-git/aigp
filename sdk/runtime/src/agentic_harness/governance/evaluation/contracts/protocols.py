"""Dependency-inversion contracts for evaluation infrastructure."""

from __future__ import annotations

from collections.abc import Iterable
from typing import Protocol, runtime_checkable

from agentic_harness.governance.evaluation.contracts.models import (
    DatasetManifest,
    EvaluationCase,
    EvaluationResult,
    EvaluationRun,
    EvaluationScore,
    TrajectoryEvidence,
)


@runtime_checkable
class DatasetSource(Protocol):
    """Loads a versioned manifest and its cases."""

    def manifest(self) -> DatasetManifest: ...

    def cases(self) -> Iterable[EvaluationCase]: ...


@runtime_checkable
class TrajectorySource(Protocol):
    """Resolves normalized execution evidence for a dataset case."""

    def evidence_for(self, case: EvaluationCase) -> TrajectoryEvidence: ...


@runtime_checkable
class Evaluator(Protocol):
    """Deterministically evaluates one case and its observed trajectory."""

    @property
    def name(self) -> str: ...

    def evaluate(
        self,
        case: EvaluationCase,
        evidence: TrajectoryEvidence,
    ) -> EvaluationResult: ...


@runtime_checkable
class Judge(Protocol):
    """Produces one or more scores, potentially using an external model."""

    @property
    def name(self) -> str: ...

    def score(
        self,
        case: EvaluationCase,
        evidence: TrajectoryEvidence,
    ) -> tuple[EvaluationScore, ...]: ...


@runtime_checkable
class ResultSink(Protocol):
    """Persists or publishes an immutable completed run."""

    def write(self, run: EvaluationRun) -> None: ...
