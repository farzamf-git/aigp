"""Provider-neutral conformance checks shared by AIGP consumers."""

from __future__ import annotations

from collections.abc import Iterable, Mapping, Sequence
from typing import Any

from pydantic import Field

from agentic_harness.execution.orchestration import (
    MastFailureMode,
    OrchestrationOutcome,
    OrchestrationPlan,
)
from agentic_harness.shared.contracts import ImmutableSchema


class OrchestrationConformanceReport(ImmutableSchema):
    """Evidence that one adapter respected the canonical execution contract."""

    plan_digest: str = Field(pattern=r"^sha256:[0-9a-f]{64}$")
    terminal_code: str = Field(min_length=1)
    completed_steps: tuple[str, ...]
    event_names: tuple[str, ...]
    mast_mode_count: int = Field(ge=0)


def certify_orchestration_evidence(
    *,
    plan: OrchestrationPlan,
    outcome: OrchestrationOutcome,
    events: Sequence[tuple[str, Mapping[str, Any]]],
    covered_mast_modes: Iterable[MastFailureMode] = (),
) -> OrchestrationConformanceReport:
    """Fail when an adapter omits canonical completion or bounded evidence."""

    if outcome.graph_digest != plan.digest:
        raise AssertionError("outcome graph digest does not match the certified plan")
    if outcome.graph_name != plan.name or outcome.graph_version != plan.version:
        raise AssertionError("outcome graph identity does not match the certified plan")
    terminal = plan.graph.terminal_step
    if terminal is not None and terminal.id not in outcome.completed:
        raise AssertionError("terminal verification step was not completed")
    termination = [fields for name, fields in events if name == "orchestration.termination"]
    if len(termination) != 1:
        raise AssertionError("exactly one orchestration.termination event is required")
    evidence = termination[0]
    for required in (
        "terminal_code",
        "graph_digest",
        "node_invocations",
        "handoffs",
        "elapsed_seconds",
    ):
        if required not in evidence:
            raise AssertionError(f"termination evidence is missing {required!r}")
    if evidence["graph_digest"] != plan.digest:
        raise AssertionError("termination evidence graph digest mismatch")
    covered = tuple(dict.fromkeys(covered_mast_modes))
    return OrchestrationConformanceReport(
        plan_digest=plan.digest,
        terminal_code=outcome.terminal_code.value,
        completed_steps=outcome.completed,
        event_names=tuple(name for name, _ in events),
        mast_mode_count=len(covered),
    )


def require_complete_mast_coverage(modes: Iterable[MastFailureMode]) -> None:
    """Require one deterministic regression fixture for every MAST mode."""

    supplied = set(modes)
    missing = set(MastFailureMode) - supplied
    unknown = supplied - set(MastFailureMode)
    if missing or unknown:
        detail = {
            "missing": sorted(item.value for item in missing),
            "unknown": sorted(str(item) for item in unknown),
        }
        raise AssertionError(f"incomplete MAST regression coverage: {detail}")


__all__ = [
    "OrchestrationConformanceReport",
    "certify_orchestration_evidence",
    "require_complete_mast_coverage",
]
