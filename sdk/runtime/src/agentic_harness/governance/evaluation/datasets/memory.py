"""In-memory dataset adapter for local development and deterministic tests."""

from __future__ import annotations

from collections.abc import Iterable

from agentic_harness.governance.evaluation.contracts.models import DatasetManifest, EvaluationCase


class InMemoryDataset:
    """A deterministic dataset source backed by immutable tuples."""

    def __init__(
        self,
        manifest: DatasetManifest,
        cases: Iterable[EvaluationCase],
    ) -> None:
        self._manifest = manifest
        self._cases = tuple(cases)

    def manifest(self) -> DatasetManifest:
        return self._manifest

    def cases(self) -> tuple[EvaluationCase, ...]:
        return self._cases
