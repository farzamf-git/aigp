"""Framework-neutral orchestration step definitions."""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass

from agentic_harness.execution.orchestration.definitions.policy import (
    AcceptanceCriteria,
    DynamicExpansionPolicy,
    JoinPolicy,
    VerificationPolicy,
)

Precondition = Callable[[object], bool]
DONE = "DONE"


@dataclass(frozen=True, slots=True)
class LoopPolicy:
    """A declared, bounded loop without encoding a cyclic dependency graph."""

    max_iterations: int
    termination_condition_ref: str

    def __post_init__(self) -> None:
        if not 1 <= self.max_iterations <= 100:
            raise ValueError("LoopPolicy.max_iterations must be between 1 and 100")
        if not self.termination_condition_ref.strip():
            raise ValueError("LoopPolicy.termination_condition_ref must be non-empty")


@dataclass(frozen=True, slots=True)
class Step:
    """One typed node in an orchestration graph.

    The first four fields preserve the original public constructor. The
    remaining metadata lets strict profiles validate contracts, context,
    authorization, registry targets, and bounded loops before execution.
    """

    id: str
    description: str
    precondition: Precondition
    terminal: bool = False
    depends_on: tuple[str, ...] = ()
    target_ref: str | None = None
    operation: str | None = None
    input_contract_ref: str | None = None
    output_contract_ref: str | None = None
    authorization_action: str | None = None
    context_fields: tuple[str, ...] = ()
    loop: LoopPolicy | None = None
    optional: bool = False
    verification_required: bool = False
    role_ref: str | None = None
    condition_ref: str | None = None
    join: JoinPolicy = JoinPolicy()
    acceptance: AcceptanceCriteria | None = None
    verification: VerificationPolicy | None = None
    dynamic_expansion: DynamicExpansionPolicy | None = None

    def __post_init__(self) -> None:
        if not self.id.strip():
            raise ValueError("Step.id must be non-empty")
        if self.id in self.depends_on:
            raise ValueError("a step cannot depend on itself")
        if len(self.depends_on) != len(set(self.depends_on)):
            raise ValueError("Step.depends_on must be unique")
        if len(self.context_fields) != len(set(self.context_fields)):
            raise ValueError("Step.context_fields must be unique")
        if self.join.mode.value == "quorum" and self.join.quorum is not None:
            if self.join.quorum > len(self.depends_on):
                raise ValueError("Step join quorum cannot exceed dependency count")
        if self.dynamic_expansion is not None and self.terminal:
            raise ValueError("terminal steps cannot dynamically expand the graph")
        if self.verification is not None and not (
            self.verification_required or self.terminal
        ):
            raise ValueError(
                "VerificationPolicy requires verification_required=True or a terminal step"
            )

    def dependencies_satisfied(self, completed: set[str]) -> bool:
        """Return whether this step's deterministic join is satisfied."""

        return self.join.satisfied(self.depends_on, completed)
