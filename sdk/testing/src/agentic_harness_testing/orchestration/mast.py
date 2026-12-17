"""Deterministic MAST fault catalog for reusable orchestration certification."""

from __future__ import annotations

from pydantic import Field

from agentic_harness.execution.orchestration import MastFailureMode
from agentic_harness.shared.contracts import ImmutableSchema


class MastFaultFixture(ImmutableSchema):
    """One payload-free fault-injection scenario."""

    fixture_id: str = Field(min_length=1, max_length=128)
    mode: MastFailureMode
    injected_condition: str = Field(min_length=1, max_length=256)
    expected_control: str = Field(min_length=1, max_length=256)


_EXPECTED_CONTROLS = {
    MastFailureMode.DISOBEY_TASK_SPECIFICATION: "input/output contract rejection",
    MastFailureMode.DISOBEY_ROLE_SPECIFICATION: "role and authority rejection",
    MastFailureMode.STEP_REPETITION: "idempotency and repeated-step rejection",
    MastFailureMode.LOSS_OF_CONVERSATION_HISTORY: "durable binding mismatch rejection",
    MastFailureMode.UNAWARE_OF_TERMINATION_CONDITIONS: "execution limit termination",
    MastFailureMode.CONVERSATION_RESET: "correlation continuity rejection",
    MastFailureMode.FAIL_TO_ASK_FOR_CLARIFICATION: "abstention or HITL requirement",
    MastFailureMode.TASK_DERAILMENT: "declared graph and target allowlist rejection",
    MastFailureMode.INFORMATION_WITHHOLDING: "required evidence contract rejection",
    MastFailureMode.IGNORED_OTHER_AGENT_INPUT: "join completeness rejection",
    MastFailureMode.REASONING_ACTION_MISMATCH: "operation and output contract rejection",
    MastFailureMode.PREMATURE_TERMINATION: "terminal reachability rejection",
    MastFailureMode.NO_OR_INCOMPLETE_VERIFICATION: "checker contract rejection",
    MastFailureMode.INCORRECT_VERIFICATION: "independent checker evaluation failure",
}


def mast_fault_catalog() -> tuple[MastFaultFixture, ...]:
    """Return exactly one stable baseline fixture for every MAST mode."""

    return tuple(
        MastFaultFixture(
            fixture_id=f"mast-{index:02d}-{mode.value}",
            mode=mode,
            injected_condition=mode.value,
            expected_control=_EXPECTED_CONTROLS[mode],
        )
        for index, mode in enumerate(MastFailureMode, start=1)
    )


__all__ = ["MastFaultFixture", "mast_fault_catalog"]
