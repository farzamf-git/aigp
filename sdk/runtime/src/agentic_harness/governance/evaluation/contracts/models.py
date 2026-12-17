"""Immutable contracts shared by evaluation runners, providers, and hosts."""

from __future__ import annotations

import re
from datetime import UTC, datetime
from enum import StrEnum
from typing import Any

from pydantic import Field, model_validator

from agentic_harness.governance.evaluation.contracts.immutability import (
    DeepImmutableSchema as ImmutableSchema,
)
from agentic_harness.shared.contracts import SafeReference


def utc_now() -> datetime:
    """Return a timezone-aware UTC timestamp."""
    return datetime.now(UTC)


class MatchMode(StrEnum):
    """How a structured expected value is compared with an observed value."""

    EXACT = "exact"
    SUBSET = "subset"


class SpanStatus(StrEnum):
    """Portable status for a span captured in evaluation evidence."""

    UNSET = "unset"
    OK = "ok"
    ERROR = "error"


class IdentityControlDecision(StrEnum):
    """Expected or observed outcome of an identity conformance control."""

    ALLOW = "allow"
    DENY = "deny"


class EvaluationSubjectKind(StrEnum):
    """Exact managed subject whose behavior an evaluation certifies."""

    AGENTCORE_RUNTIME = "agentcore_runtime"
    AGENTCORE_HARNESS = "agentcore_harness"
    GATEWAY_TARGET = "gateway_target"


class EvaluationSubjectRef(ImmutableSchema):
    """Version/endpoint-pinned subject with an opaque evidence reference."""

    kind: EvaluationSubjectKind
    resource_arn: str = Field(min_length=20, max_length=2048)
    version: str = Field(min_length=1, max_length=128)
    evidence_ref: SafeReference
    endpoint_arn: str | None = Field(default=None, min_length=20, max_length=2048)
    endpoint_name: str | None = Field(default=None, min_length=1, max_length=100)

    @model_validator(mode="after")
    def _harness_endpoint_is_pinned(self) -> EvaluationSubjectRef:
        if self.kind is EvaluationSubjectKind.AGENTCORE_HARNESS:
            if not self.endpoint_arn or not self.endpoint_name:
                raise ValueError("AgentCore Harness subjects require an exact named endpoint ARN")
            harness_pattern = (
                r"^arn:[^:]+:bedrock-agentcore:[a-z0-9-]+:[0-9]{12}:"
                r"harness/[A-Za-z][A-Za-z0-9_]{0,39}-[A-Za-z0-9]{10}$"
            )
            endpoint_pattern = (
                re.escape(self.resource_arn)
                + r"/harness-endpoint/"
                + re.escape(self.endpoint_name)
                + r"$"
            )
            if not re.fullmatch(harness_pattern, self.resource_arn):
                raise ValueError("AgentCore Harness subject ARN is invalid")
            if not re.fullmatch(r"[1-9][0-9]{0,4}", self.version):
                raise ValueError("AgentCore Harness subject version is invalid")
            if not re.fullmatch(endpoint_pattern, self.endpoint_arn):
                raise ValueError("AgentCore Harness endpoint ARN does not belong to the subject")
        return self


class IdentityControlEvidence(ImmutableSchema):
    """Content-free identity control result suitable for regression datasets."""

    control_id: str = Field(min_length=1, max_length=128)
    expected: IdentityControlDecision
    observed: IdentityControlDecision
    decision_ref: str | None = Field(default=None, min_length=1, max_length=256)
    authority_ref: str | None = Field(default=None, min_length=1, max_length=256)
    actor_binding_ref: str | None = Field(default=None, min_length=1, max_length=256)
    target_ref: str | None = Field(default=None, min_length=1, max_length=512)


class DatasetManifest(ImmutableSchema):
    """Identity and provenance for a versioned evaluation dataset."""

    name: str = Field(min_length=1)
    version: str = Field(min_length=1)
    description: str | None = None
    source: str | None = None
    case_ids: tuple[str, ...] = ()
    tags: tuple[str, ...] = ()
    attributes: dict[str, Any] = Field(default_factory=dict)


class EvaluationCase(ImmutableSchema):
    """One versioned evaluation input and its expected outcome."""

    case_id: str = Field(min_length=1)
    input: Any
    expected: Any = None
    tags: tuple[str, ...] = ()
    attributes: dict[str, Any] = Field(default_factory=dict)


class ToolCallEvidence(ImmutableSchema):
    """A privacy-conscious record of one tool invocation."""

    name: str = Field(min_length=1)
    succeeded: bool = True
    latency_ms: float = Field(default=0.0, ge=0.0)
    error_type: str | None = None
    attributes: dict[str, Any] = Field(default_factory=dict)


class SpanEvidence(ImmutableSchema):
    """A normalized span retained for deterministic trajectory assertions."""

    name: str = Field(min_length=1)
    duration_ms: float = Field(default=0.0, ge=0.0)
    status: SpanStatus = SpanStatus.UNSET
    attributes: dict[str, Any] = Field(default_factory=dict)


class ArchitectureEfficiencyEvidence(ImmutableSchema):
    """Bounded, content-free measurements of one production agent trajectory.

    Counts describe architecture shape rather than prompts, tool names, model
    identifiers, or business data. Every field is optional so existing
    trajectory producers remain compatible and hosts can adopt measurements
    incrementally. A configured evaluator control fails closed when its
    corresponding measurement is absent.
    """

    agent_hops: int | None = Field(default=None, ge=0, le=10_000)
    model_invocations: int | None = Field(default=None, ge=0, le=10_000)
    context_duplication_ratio: float | None = Field(default=None, ge=0.0, le=1.0)
    inherited_context_growth_ratio: float | None = Field(
        default=None,
        ge=0.0,
        le=1_000.0,
    )
    tools_exposed: int | None = Field(default=None, ge=0, le=100_000)
    tools_loaded: int | None = Field(default=None, ge=0, le=100_000)
    tools_invoked: int | None = Field(default=None, ge=0, le=100_000)
    sequential_critical_path_ratio: float | None = Field(
        default=None,
        ge=0.0,
        le=1.0,
    )
    known_intent: bool | None = None
    deterministic_bypass_used: bool | None = None

    @model_validator(mode="after")
    def _tool_counts_are_consistent(self) -> ArchitectureEfficiencyEvidence:
        if (
            self.tools_exposed is not None
            and self.tools_loaded is not None
            and self.tools_loaded > self.tools_exposed
        ):
            raise ValueError("tools_loaded must not exceed tools_exposed")
        if (
            self.tools_loaded is not None
            and self.tools_invoked is not None
            and self.tools_invoked > self.tools_loaded
        ):
            raise ValueError("tools_invoked must not exceed tools_loaded")
        return self


class TrajectoryEvidence(ImmutableSchema):
    """Normalized execution evidence consumed by evaluators.

    An observability implementation translates its native traces into this
    model. The evaluation package never imports or configures that
    implementation.
    """

    case_id: str = Field(min_length=1)
    output: Any = None
    trace_id: str | None = None
    session_id: str | None = None
    started_at: datetime | None = None
    completed_at: datetime | None = None
    latency_ms: float = Field(default=0.0, ge=0.0)
    input_tokens: int = Field(default=0, ge=0)
    output_tokens: int = Field(default=0, ge=0)
    tool_calls: tuple[ToolCallEvidence, ...] = ()
    spans: tuple[SpanEvidence, ...] = ()
    identity_controls: tuple[IdentityControlEvidence, ...] = ()
    architecture_efficiency: ArchitectureEfficiencyEvidence | None = None
    references: tuple[SafeReference, ...] = ()
    attributes: dict[str, Any] = Field(default_factory=dict)

    @property
    def total_tokens(self) -> int:
        """Total observed input and output tokens."""
        return self.input_tokens + self.output_tokens


class EvaluationScore(ImmutableSchema):
    """One normalized score emitted by an evaluator."""

    name: str = Field(min_length=1)
    value: float = Field(ge=0.0, le=1.0)
    passed: bool
    threshold: float | None = Field(default=None, ge=0.0, le=1.0)
    reason: str | None = None
    attributes: dict[str, Any] = Field(default_factory=dict)


class EvaluationResult(ImmutableSchema):
    """The result of one evaluator applied to one case."""

    case_id: str = Field(min_length=1)
    evaluator: str = Field(min_length=1)
    scores: tuple[EvaluationScore, ...]
    passed: bool
    duration_ms: float = Field(default=0.0, ge=0.0)
    error: str | None = None
    attributes: dict[str, Any] = Field(default_factory=dict)

    @model_validator(mode="after")
    def _result_matches_scores(self) -> EvaluationResult:
        if self.error is None and self.scores and self.passed != all(s.passed for s in self.scores):
            raise ValueError("result passed flag must match its scores")
        return self


class RunSummary(ImmutableSchema):
    """Aggregate quality and operational measurements for an evaluation run."""

    total_cases: int = Field(ge=0)
    total_evaluations: int = Field(ge=0)
    passed_evaluations: int = Field(ge=0)
    failed_evaluations: int = Field(ge=0)
    pass_rate: float = Field(ge=0.0, le=1.0)
    mean_score: float = Field(ge=0.0, le=1.0)
    mean_latency_ms: float = Field(ge=0.0)
    mean_tokens: float = Field(ge=0.0)


class RegressionBudget(ImmutableSchema):
    """Absolute and baseline-relative limits enforced by the runner."""

    max_failure_rate: float = Field(default=0.0, ge=0.0, le=1.0)
    min_mean_score: float = Field(default=1.0, ge=0.0, le=1.0)
    max_score_regression: float | None = Field(default=None, ge=0.0, le=1.0)
    max_latency_regression_percent: float | None = Field(default=None, ge=0.0)
    max_token_regression_percent: float | None = Field(default=None, ge=0.0)


class BudgetCheck(ImmutableSchema):
    """The outcome of checking a run against its regression budget."""

    passed: bool
    violations: tuple[str, ...] = ()


class EvaluationRun(ImmutableSchema):
    """Complete immutable result of evaluating a dataset version."""

    run_id: str = Field(min_length=1)
    dataset: DatasetManifest
    started_at: datetime
    completed_at: datetime
    results: tuple[EvaluationResult, ...]
    summary: RunSummary
    budget_check: BudgetCheck | None = None
    attributes: dict[str, Any] = Field(default_factory=dict)
