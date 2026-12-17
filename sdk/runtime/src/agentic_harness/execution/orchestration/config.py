"""Reusable orchestration topology and planner configuration."""

from __future__ import annotations

from decimal import Decimal

from pydantic import Field

from agentic_harness.execution.orchestration.definitions import ExecutionLimits
from agentic_harness.shared.config import ConfigModel


class BaseOrchestrationConfig(ConfigModel):
    """Portable graph topology and sequencing selectors."""

    topology: str = Field(default="single", pattern=r"^(single|multi)$")
    mode: str = Field(default="sequential", pattern=r"^(sequential|planned)$")
    planner_max_iterations: int = Field(default=8, ge=1, le=100)
    max_node_invocations: int = Field(default=1_000, ge=1)
    max_handoffs: int = Field(default=1_000, ge=1)
    max_elapsed_seconds: float = Field(default=172_800, gt=0)
    max_retries: int | None = Field(default=None, ge=0)
    max_tool_calls: int | None = Field(default=None, ge=0)
    max_input_tokens: int | None = Field(default=None, ge=0)
    max_output_tokens: int | None = Field(default=None, ge=0)
    max_cost_usd: Decimal | None = Field(default=None, ge=0)
    max_no_progress_iterations: int = Field(default=3, ge=1)
    convergence_threshold: float | None = Field(default=None, ge=0, le=1)

    def execution_limits(self) -> ExecutionLimits:
        """Build the reusable execution envelope selected by the consumer."""

        return ExecutionLimits(
            max_iterations=self.planner_max_iterations,
            max_node_invocations=self.max_node_invocations,
            max_handoffs=self.max_handoffs,
            max_elapsed_seconds=self.max_elapsed_seconds,
            max_retries=self.max_retries,
            max_tool_calls=self.max_tool_calls,
            max_input_tokens=self.max_input_tokens,
            max_output_tokens=self.max_output_tokens,
            max_cost_usd=self.max_cost_usd,
            max_no_progress_iterations=self.max_no_progress_iterations,
            convergence_threshold=self.convergence_threshold,
        )


__all__ = ["BaseOrchestrationConfig"]
