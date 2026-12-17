"""In-memory normalized trajectory adapter."""

from __future__ import annotations

from collections.abc import Iterable

from agentic_harness.governance.evaluation.contracts.models import (
    EvaluationCase,
    TrajectoryEvidence,
)


class InMemoryTrajectories:
    """A trajectory source keyed by case id."""

    def __init__(self, evidence: Iterable[TrajectoryEvidence]) -> None:
        self._evidence = {item.case_id: item for item in evidence}

    def evidence_for(self, case: EvaluationCase) -> TrajectoryEvidence:
        try:
            return self._evidence[case.case_id]
        except KeyError as error:
            raise KeyError(f"no trajectory evidence for case {case.case_id!r}") from error
