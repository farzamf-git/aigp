"""Immutable orchestration outcomes."""

from pydantic import Field

from agentic_harness.execution.orchestration.definitions.policy import TerminalReason
from agentic_harness.shared.contracts import ImmutableSchema


class OrchestrationOutcome(ImmutableSchema):
    """Framework-neutral record of how an orchestration terminated."""

    completed: tuple[str, ...] = ()
    terminal_reason: str = Field(min_length=1)
    planner_used: bool = False
    graph_name: str | None = None
    graph_version: str | None = None
    terminal_code: TerminalReason = TerminalReason.COMPLETED
    graph_digest: str | None = Field(default=None, pattern=r"^sha256:[0-9a-f]{64}$")

    def ran(self, step_id: str) -> bool:
        return step_id in self.completed
