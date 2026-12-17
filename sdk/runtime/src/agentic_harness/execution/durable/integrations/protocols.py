"""Narrow dependency-inversion ports for Durable capability integrations."""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass
from typing import Any, Protocol, runtime_checkable

from agentic_harness.execution.durable.contracts import ReuseKind, StepOutcome
from agentic_harness.shared.observability import (
    CanonicalEvidence,
    IdentityEvidence,
    JourneyContext,
    JourneyContinuation,
    SpanContextReference,
)


@runtime_checkable
class StepRunner(Protocol):
    """Legacy workload seam retained for compatibility."""

    async def run_step(self, run_id: str, step: str) -> None: ...


@runtime_checkable
class DurableStepRunner(Protocol):
    """Runs one orchestration-selected step and returns reference-only evidence."""

    async def run_step(
        self,
        execution_id: str,
        step_id: str,
        attempt: int,
    ) -> StepOutcome: ...


@runtime_checkable
class TransitionProvider(Protocol):
    """Supplied by Orchestration; Durable never calculates business order."""

    def next_step(
        self,
        execution_id: str,
        completed_steps: frozenset[str],
    ) -> str | None: ...


@runtime_checkable
class CheckpointStore(Protocol):
    """Legacy checkpoint persistence seam retained for current consumers."""

    def completed_steps(self, run_id: str) -> set[str]: ...

    def checkpoint(self, run_id: str, step: str) -> None: ...

    def record_attempt(self, run_id: str, step: str, error: str) -> int: ...

    def mark_dead_letter(self, run_id: str, step: str, reason: str) -> None: ...

    def should_skip(self, run_id: str, step: str) -> bool: ...


@runtime_checkable
class ContinuationStore(Protocol):
    """Correlation-only continuation state; never credentials or authority."""

    def load(self, run_id: str) -> JourneyContinuation | None: ...

    def save(self, run_id: str, continuation: JourneyContinuation) -> None: ...

    def clear(self, run_id: str) -> None: ...


@runtime_checkable
class AuthorityGate(Protocol):
    """Reloads and validates current authority at every reuse/commit boundary."""

    def before_start(self, execution_id: str) -> None: ...

    def before_step(self, execution_id: str, step_id: str, attempt: int) -> None: ...

    def before_reuse(
        self,
        execution_id: str,
        step_id: str,
        reuse_kind: ReuseKind,
    ) -> None: ...

    def before_completion(self, execution_id: str) -> None: ...


@dataclass(frozen=True, slots=True)
class ReuseDecision:
    """Safe reference returned after authorization, never before it."""

    kind: ReuseKind = ReuseKind.NONE
    output_ref: str | None = None
    output_digest: str | None = None


@runtime_checkable
class ReuseProvider(Protocol):
    """Optional cache/skip integration evaluated only after authority."""

    def evaluate(
        self,
        execution_id: str,
        step_id: str,
        attempt: int,
    ) -> ReuseDecision: ...


IdentityEvidenceProvider = Callable[[str], IdentityEvidence | None]
StepAuthorityValidator = Callable[[str, str, IdentityEvidence | None], None]
JourneyProvider = Callable[[str], JourneyContext | None]
SpanContextProvider = Callable[[], SpanContextReference | None]
DurableEvidenceSink = Callable[[CanonicalEvidence], None]
FailureClassifier = Callable[[BaseException], tuple[str, bool]]
Instrumentation = Any


__all__ = [
    "AuthorityGate",
    "CheckpointStore",
    "ContinuationStore",
    "DurableEvidenceSink",
    "DurableStepRunner",
    "FailureClassifier",
    "IdentityEvidenceProvider",
    "Instrumentation",
    "JourneyProvider",
    "ReuseDecision",
    "ReuseProvider",
    "SpanContextProvider",
    "StepAuthorityValidator",
    "StepRunner",
    "TransitionProvider",
]
