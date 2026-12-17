"""Stable, payload-free failure classification."""

from __future__ import annotations

from enum import StrEnum

from agentic_harness.execution.orchestration.evidence.mast import MastFailureMode


class FailureClass(StrEnum):
    SPECIFICATION = "specification_ambiguity"
    COORDINATION = "coordination_breakdown"
    VERIFICATION = "verification_gap"
    AUTHORIZATION = "authorization_denied"
    CONTRACT = "contract_violation"
    BUDGET = "budget_exhausted"
    TIMEOUT = "timeout"
    RUNTIME = "runtime_failure"


_MAST_DEFAULTS = {
    FailureClass.SPECIFICATION: MastFailureMode.DISOBEY_TASK_SPECIFICATION,
    FailureClass.COORDINATION: MastFailureMode.TASK_DERAILMENT,
    FailureClass.VERIFICATION: MastFailureMode.NO_OR_INCOMPLETE_VERIFICATION,
}


def classify_failure(error: BaseException) -> FailureClass:
    """Map exceptions to a bounded class without exposing messages or payloads."""

    name = type(error).__name__.lower()
    if isinstance(error, PermissionError):
        return FailureClass.AUTHORIZATION
    if isinstance(error, TimeoutError):
        return FailureClass.TIMEOUT
    if "contract" in name or "validation" in name:
        return FailureClass.CONTRACT
    if "budget" in name or "quota" in name or "rate" in name:
        return FailureClass.BUDGET
    if "verify" in name or "quality" in name:
        return FailureClass.VERIFICATION
    return FailureClass.RUNTIME


def default_mast_mode(failure_class: FailureClass) -> MastFailureMode | None:
    """Return a conservative MAST mode only for taxonomy-owned failures."""

    return _MAST_DEFAULTS.get(failure_class)
