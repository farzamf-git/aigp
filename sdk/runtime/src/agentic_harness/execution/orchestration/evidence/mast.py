"""MAST multi-agent failure taxonomy used for evaluation and release gates."""

from __future__ import annotations

from enum import StrEnum


class MastCategory(StrEnum):
    """The three top-level MAST failure categories."""

    SYSTEM_DESIGN = "system_design"
    INTER_AGENT_MISALIGNMENT = "inter_agent_misalignment"
    TASK_VERIFICATION = "task_verification"


class MastFailureMode(StrEnum):
    """The fourteen MAST failure modes from Cemri et al. (NeurIPS 2025)."""

    DISOBEY_TASK_SPECIFICATION = "disobey_task_specification"
    DISOBEY_ROLE_SPECIFICATION = "disobey_role_specification"
    STEP_REPETITION = "step_repetition"
    LOSS_OF_CONVERSATION_HISTORY = "loss_of_conversation_history"
    UNAWARE_OF_TERMINATION_CONDITIONS = "unaware_of_termination_conditions"
    CONVERSATION_RESET = "conversation_reset"
    FAIL_TO_ASK_FOR_CLARIFICATION = "fail_to_ask_for_clarification"
    TASK_DERAILMENT = "task_derailment"
    INFORMATION_WITHHOLDING = "information_withholding"
    IGNORED_OTHER_AGENT_INPUT = "ignored_other_agent_input"
    REASONING_ACTION_MISMATCH = "reasoning_action_mismatch"
    PREMATURE_TERMINATION = "premature_termination"
    NO_OR_INCOMPLETE_VERIFICATION = "no_or_incomplete_verification"
    INCORRECT_VERIFICATION = "incorrect_verification"

    @property
    def category(self) -> MastCategory:
        if self in _SYSTEM_DESIGN:
            return MastCategory.SYSTEM_DESIGN
        if self in _MISALIGNMENT:
            return MastCategory.INTER_AGENT_MISALIGNMENT
        return MastCategory.TASK_VERIFICATION


_SYSTEM_DESIGN = frozenset(
    {
        MastFailureMode.DISOBEY_TASK_SPECIFICATION,
        MastFailureMode.DISOBEY_ROLE_SPECIFICATION,
        MastFailureMode.STEP_REPETITION,
        MastFailureMode.LOSS_OF_CONVERSATION_HISTORY,
        MastFailureMode.UNAWARE_OF_TERMINATION_CONDITIONS,
    }
)
_MISALIGNMENT = frozenset(
    {
        MastFailureMode.CONVERSATION_RESET,
        MastFailureMode.FAIL_TO_ASK_FOR_CLARIFICATION,
        MastFailureMode.TASK_DERAILMENT,
        MastFailureMode.INFORMATION_WITHHOLDING,
        MastFailureMode.IGNORED_OTHER_AGENT_INPUT,
        MastFailureMode.REASONING_ACTION_MISMATCH,
    }
)


def mast_modes_by_category() -> dict[MastCategory, tuple[MastFailureMode, ...]]:
    """Return the complete stable taxonomy grouped for conformance checks."""

    return {
        category: tuple(mode for mode in MastFailureMode if mode.category is category)
        for category in MastCategory
    }


__all__ = [
    "MastCategory",
    "MastFailureMode",
    "mast_modes_by_category",
]
