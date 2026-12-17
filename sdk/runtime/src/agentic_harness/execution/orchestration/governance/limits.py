"""Deterministic execution-limit accounting shared by every engine."""

from __future__ import annotations

from collections.abc import Callable
from decimal import Decimal
from time import monotonic
from typing import Protocol, runtime_checkable

from pydantic import Field

from agentic_harness.execution.orchestration.definitions import ExecutionLimits, Step
from agentic_harness.shared.contracts import ImmutableSchema


class ExecutionUsage(ImmutableSchema):
    """Cumulative externally owned usage observed for one execution."""

    retries: int = Field(default=0, ge=0)
    tool_calls: int = Field(default=0, ge=0)
    input_tokens: int = Field(default=0, ge=0)
    output_tokens: int = Field(default=0, ge=0)
    cost_usd: Decimal = Field(default=Decimal("0"), ge=0)


@runtime_checkable
class ExecutionUsageProvider(Protocol):
    """Port implemented by FinOps/Gateway/Inference/Durable compositions."""

    def __call__(self) -> ExecutionUsage: ...


class ExecutionLimitExceeded(RuntimeError):
    """Raised before dispatch when an execution envelope is exhausted."""

    def __init__(self, dimension: str, observed: int | float | Decimal, limit: object) -> None:
        self.dimension = dimension
        self.observed = observed
        self.limit = limit
        super().__init__(f"execution limit exhausted: {dimension}")


class ExecutionLimitGuard:
    """Track local structural limits and consume external cumulative usage."""

    def __init__(
        self,
        limits: ExecutionLimits,
        *,
        usage_provider: ExecutionUsageProvider | None = None,
        clock: Callable[[], float] = monotonic,
    ) -> None:
        self._limits = limits
        self._usage_provider = usage_provider
        self._clock = clock
        self._started_at = clock()
        self._iterations = 0
        self._node_invocations = 0
        self._handoffs = 0
        self._no_progress_iterations = 0
        self._last_progress_marker: object = _UNSET

    def begin_iteration(self, *, progress_marker: object) -> None:
        """Account for one planning/loop iteration before model selection."""

        self._iterations += 1
        if self._last_progress_marker is not _UNSET and progress_marker == self._last_progress_marker:
            self._no_progress_iterations += 1
        else:
            self._no_progress_iterations = 0
        self._last_progress_marker = progress_marker
        self._check()

    def before_step(self, step: Step) -> None:
        """Account for one governed node dispatch."""

        self._node_invocations += 1
        if step.target_ref is not None:
            self._handoffs += 1
        self._check()

    def check(self) -> None:
        """Check limits without incrementing structural counters."""

        self._check()

    def snapshot(self) -> dict[str, int | float | str]:
        """Return bounded content-free counters for evidence."""

        usage = self._usage()
        return {
            "iterations": self._iterations,
            "node_invocations": self._node_invocations,
            "handoffs": self._handoffs,
            "no_progress_iterations": self._no_progress_iterations,
            "elapsed_seconds": round(self._elapsed(), 6),
            "retries": usage.retries,
            "tool_calls": usage.tool_calls,
            "input_tokens": usage.input_tokens,
            "output_tokens": usage.output_tokens,
            "cost_usd": str(usage.cost_usd),
        }

    def _elapsed(self) -> float:
        return max(0.0, self._clock() - self._started_at)

    def _usage(self) -> ExecutionUsage:
        if self._usage_provider is None:
            return ExecutionUsage()
        usage = self._usage_provider()
        if not isinstance(usage, ExecutionUsage):
            raise TypeError("ExecutionUsageProvider must return ExecutionUsage")
        return usage

    def _check(self) -> None:
        limits = self._limits
        structural = (
            ("iterations", self._iterations, limits.max_iterations),
            ("node_invocations", self._node_invocations, limits.max_node_invocations),
            ("handoffs", self._handoffs, limits.max_handoffs),
            ("elapsed_seconds", self._elapsed(), limits.max_elapsed_seconds),
            (
                "no_progress_iterations",
                self._no_progress_iterations,
                limits.max_no_progress_iterations,
            ),
        )
        for dimension, observed, limit in structural:
            if observed > limit:
                raise ExecutionLimitExceeded(dimension, observed, limit)

        usage = self._usage()
        external = (
            ("retries", usage.retries, limits.max_retries),
            ("tool_calls", usage.tool_calls, limits.max_tool_calls),
            ("input_tokens", usage.input_tokens, limits.max_input_tokens),
            ("output_tokens", usage.output_tokens, limits.max_output_tokens),
            ("cost_usd", usage.cost_usd, limits.max_cost_usd),
        )
        for dimension, observed, limit in external:
            if limit is not None and observed > limit:
                raise ExecutionLimitExceeded(dimension, observed, limit)


_UNSET = object()

__all__ = [
    "ExecutionLimitExceeded",
    "ExecutionLimitGuard",
    "ExecutionUsage",
    "ExecutionUsageProvider",
]
