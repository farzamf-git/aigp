"""Deterministic evaluators for agent outcomes and operational budgets."""

from __future__ import annotations

import time
from collections.abc import Callable, Mapping, Sequence
from typing import Any

from agentic_harness.governance.evaluation.contracts.models import (
    EvaluationCase,
    EvaluationResult,
    EvaluationScore,
    MatchMode,
    TrajectoryEvidence,
)

Normalizer = Callable[[Any], Any]


def _identity(value: Any) -> Any:
    return value


def _result(
    *,
    case_id: str,
    evaluator: str,
    score_name: str,
    passed: bool,
    started: float,
    reason: str,
    attributes: dict[str, Any] | None = None,
) -> EvaluationResult:
    score = EvaluationScore(
        name=score_name,
        value=1.0 if passed else 0.0,
        passed=passed,
        threshold=1.0,
        reason=reason,
        attributes=attributes or {},
    )
    return EvaluationResult(
        case_id=case_id,
        evaluator=evaluator,
        scores=(score,),
        passed=passed,
        duration_ms=(time.perf_counter() - started) * 1000,
    )


def _structured_matches(expected: Any, actual: Any, mode: MatchMode) -> bool:
    if mode is MatchMode.EXACT:
        return expected == actual
    if isinstance(expected, Mapping):
        return isinstance(actual, Mapping) and all(
            key in actual and _structured_matches(value, actual[key], mode)
            for key, value in expected.items()
        )
    if isinstance(expected, Sequence) and not isinstance(expected, (str, bytes)):
        return (
            isinstance(actual, Sequence)
            and not isinstance(actual, (str, bytes))
            and len(expected) <= len(actual)
            and all(
                _structured_matches(value, actual[index], mode)
                for index, value in enumerate(expected)
            )
        )
    return expected == actual


def _read_path(value: Any, path: str) -> Any:
    current = value
    for part in path.split("."):
        if isinstance(current, Mapping) and part in current:
            current = current[part]
        else:
            raise KeyError(path)
    return current


class ExactMatchEvaluator:
    """Compare the expected value with the observed output."""

    name = "exact_match"

    def __init__(self, *, normalizer: Normalizer | None = None) -> None:
        self._normalizer = normalizer or _identity

    def evaluate(
        self,
        case: EvaluationCase,
        evidence: TrajectoryEvidence,
    ) -> EvaluationResult:
        started = time.perf_counter()
        passed = self._normalizer(case.expected) == self._normalizer(evidence.output)
        return _result(
            case_id=case.case_id,
            evaluator=self.name,
            score_name="exact_match",
            passed=passed,
            started=started,
            reason="observed output matched expected output"
            if passed
            else "observed output differed",
        )


class IdentityControlEvaluator:
    """Require every recorded identity control to match its expected decision."""

    name = "identity_controls"

    def evaluate(
        self,
        case: EvaluationCase,
        evidence: TrajectoryEvidence,
    ) -> EvaluationResult:
        started = time.perf_counter()
        mismatches = tuple(
            control.control_id
            for control in evidence.identity_controls
            if control.observed is not control.expected
        )
        passed = bool(evidence.identity_controls) and not mismatches
        return _result(
            case_id=case.case_id,
            evaluator=self.name,
            score_name="identity_controls",
            passed=passed,
            started=started,
            reason=(
                "all identity controls matched"
                if passed
                else "identity controls missing or mismatched"
            ),
            attributes={
                "control_count": len(evidence.identity_controls),
                "mismatch_count": len(mismatches),
            },
        )


class StructuredMatchEvaluator:
    """Compare nested data exactly or require the expected value as a subset."""

    name = "structured_match"

    def __init__(self, *, mode: MatchMode = MatchMode.SUBSET) -> None:
        self._mode = mode

    def evaluate(
        self,
        case: EvaluationCase,
        evidence: TrajectoryEvidence,
    ) -> EvaluationResult:
        started = time.perf_counter()
        passed = _structured_matches(case.expected, evidence.output, self._mode)
        return _result(
            case_id=case.case_id,
            evaluator=self.name,
            score_name=f"structured_{self._mode.value}",
            passed=passed,
            started=started,
            reason=f"observed output {'satisfied' if passed else 'did not satisfy'} "
            f"{self._mode.value} match",
        )


class OutcomeEvaluator:
    """Compare a named outcome field in expected and observed values."""

    name = "outcome"

    def __init__(self, *, path: str = "outcome") -> None:
        self._path = path

    def evaluate(
        self,
        case: EvaluationCase,
        evidence: TrajectoryEvidence,
    ) -> EvaluationResult:
        started = time.perf_counter()
        try:
            expected = _read_path(case.expected, self._path)
            actual = _read_path(evidence.output, self._path)
            passed = expected == actual
            reason = "observed outcome matched expected outcome" if passed else "outcome differed"
        except KeyError:
            passed = False
            reason = f"outcome path {self._path!r} was missing"
        return _result(
            case_id=case.case_id,
            evaluator=self.name,
            score_name="outcome",
            passed=passed,
            started=started,
            reason=reason,
            attributes={"path": self._path},
        )


class LatencyBudgetEvaluator:
    """Require trajectory latency to stay at or below a configured budget."""

    name = "latency_budget"

    def __init__(self, max_latency_ms: float, *, case_attribute: str = "max_latency_ms") -> None:
        if max_latency_ms < 0:
            raise ValueError("max_latency_ms must be non-negative")
        self._default = max_latency_ms
        self._case_attribute = case_attribute

    def evaluate(
        self,
        case: EvaluationCase,
        evidence: TrajectoryEvidence,
    ) -> EvaluationResult:
        started = time.perf_counter()
        limit = float(case.attributes.get(self._case_attribute, self._default))
        passed = evidence.latency_ms <= limit
        return _result(
            case_id=case.case_id,
            evaluator=self.name,
            score_name="latency_budget",
            passed=passed,
            started=started,
            reason=f"latency {evidence.latency_ms:g} ms "
            f"{'within' if passed else 'exceeded'} {limit:g} ms",
            attributes={"observed_ms": evidence.latency_ms, "limit_ms": limit},
        )


class TokenBudgetEvaluator:
    """Require total, input, and output tokens to remain within optional limits."""

    name = "token_budget"

    def __init__(
        self,
        max_total_tokens: int,
        *,
        max_input_tokens: int | None = None,
        max_output_tokens: int | None = None,
    ) -> None:
        limits = (max_total_tokens, max_input_tokens, max_output_tokens)
        if any(limit is not None and limit < 0 for limit in limits):
            raise ValueError("token limits must be non-negative")
        self._total = max_total_tokens
        self._input = max_input_tokens
        self._output = max_output_tokens

    def evaluate(
        self,
        case: EvaluationCase,
        evidence: TrajectoryEvidence,
    ) -> EvaluationResult:
        started = time.perf_counter()
        passed = evidence.total_tokens <= self._total
        passed = passed and (self._input is None or evidence.input_tokens <= self._input)
        passed = passed and (self._output is None or evidence.output_tokens <= self._output)
        return _result(
            case_id=case.case_id,
            evaluator=self.name,
            score_name="token_budget",
            passed=passed,
            started=started,
            reason=f"token usage {'within' if passed else 'exceeded'} configured limits",
            attributes={
                "observed_total": evidence.total_tokens,
                "max_total": self._total,
                "observed_input": evidence.input_tokens,
                "max_input": self._input,
                "observed_output": evidence.output_tokens,
                "max_output": self._output,
            },
        )


class ToolCallBudgetEvaluator:
    """Constrain tool-call count, failures, and optionally the allowed tool set."""

    name = "tool_call_budget"

    def __init__(
        self,
        max_calls: int,
        *,
        max_failures: int = 0,
        allowed_tools: frozenset[str] | None = None,
    ) -> None:
        if max_calls < 0 or max_failures < 0:
            raise ValueError("tool-call limits must be non-negative")
        self._max_calls = max_calls
        self._max_failures = max_failures
        self._allowed = allowed_tools

    def evaluate(
        self,
        case: EvaluationCase,
        evidence: TrajectoryEvidence,
    ) -> EvaluationResult:
        started = time.perf_counter()
        calls = evidence.tool_calls
        failures = sum(not call.succeeded for call in calls)
        disallowed = sorted(
            {
                call.name
                for call in calls
                if self._allowed is not None and call.name not in self._allowed
            }
        )
        passed = len(calls) <= self._max_calls and failures <= self._max_failures and not disallowed
        return _result(
            case_id=case.case_id,
            evaluator=self.name,
            score_name="tool_call_budget",
            passed=passed,
            started=started,
            reason=f"tool calls {'within' if passed else 'violated'} configured policy",
            attributes={
                "observed_calls": len(calls),
                "max_calls": self._max_calls,
                "observed_failures": failures,
                "max_failures": self._max_failures,
                "disallowed_tools": disallowed,
            },
        )


class ArchitectureEfficiencyEvaluator:
    """Detect bounded production architecture anti-patterns.

    The evaluator consumes only normalized scalar evidence. Configured controls
    fail closed when evidence is absent, while omitted controls do not require
    hosts to collect unrelated measurements.
    """

    name = "architecture_efficiency"

    def __init__(
        self,
        *,
        max_agent_hops: int | None = None,
        max_model_invocations: int | None = None,
        max_context_duplication_ratio: float | None = None,
        max_inherited_context_growth_ratio: float | None = None,
        max_tools_exposed: int | None = None,
        max_tools_loaded: int | None = None,
        max_uninvoked_tools: int | None = None,
        max_sequential_critical_path_ratio: float | None = None,
        require_deterministic_bypass_for_known_intents: bool = False,
    ) -> None:
        count_limits = (
            max_agent_hops,
            max_model_invocations,
            max_tools_exposed,
            max_tools_loaded,
            max_uninvoked_tools,
        )
        if any(limit is not None and limit < 0 for limit in count_limits):
            raise ValueError("architecture efficiency count limits must be non-negative")
        ratio_limits = (
            max_context_duplication_ratio,
            max_sequential_critical_path_ratio,
        )
        if any(limit is not None and not 0.0 <= limit <= 1.0 for limit in ratio_limits):
            raise ValueError("architecture efficiency ratios must be between 0 and 1")
        if (
            max_inherited_context_growth_ratio is not None
            and max_inherited_context_growth_ratio < 0.0
        ):
            raise ValueError("inherited context growth limit must be non-negative")

        self._max_agent_hops = max_agent_hops
        self._max_model_invocations = max_model_invocations
        self._max_context_duplication_ratio = max_context_duplication_ratio
        self._max_inherited_context_growth_ratio = max_inherited_context_growth_ratio
        self._max_tools_exposed = max_tools_exposed
        self._max_tools_loaded = max_tools_loaded
        self._max_uninvoked_tools = max_uninvoked_tools
        self._max_sequential_critical_path_ratio = max_sequential_critical_path_ratio
        self._require_deterministic_bypass = require_deterministic_bypass_for_known_intents

    def evaluate(
        self,
        case: EvaluationCase,
        evidence: TrajectoryEvidence,
    ) -> EvaluationResult:
        started = time.perf_counter()
        observed = evidence.architecture_efficiency
        violations: list[str] = []

        def check_maximum(
            name: str,
            value: int | float | None,
            limit: int | float | None,
        ) -> None:
            if limit is None:
                return
            if value is None:
                violations.append(f"{name}_missing")
            elif value > limit:
                violations.append(f"{name}_exceeded")

        check_maximum(
            "agent_hops",
            observed.agent_hops if observed else None,
            self._max_agent_hops,
        )
        check_maximum(
            "model_invocations",
            observed.model_invocations if observed else None,
            self._max_model_invocations,
        )
        check_maximum(
            "context_duplication_ratio",
            observed.context_duplication_ratio if observed else None,
            self._max_context_duplication_ratio,
        )
        check_maximum(
            "inherited_context_growth_ratio",
            observed.inherited_context_growth_ratio if observed else None,
            self._max_inherited_context_growth_ratio,
        )
        check_maximum(
            "tools_exposed",
            observed.tools_exposed if observed else None,
            self._max_tools_exposed,
        )
        check_maximum(
            "tools_loaded",
            observed.tools_loaded if observed else None,
            self._max_tools_loaded,
        )

        uninvoked_tools: int | None = None
        if observed and observed.tools_loaded is not None and observed.tools_invoked is not None:
            uninvoked_tools = observed.tools_loaded - observed.tools_invoked
        check_maximum("uninvoked_tools", uninvoked_tools, self._max_uninvoked_tools)
        check_maximum(
            "sequential_critical_path_ratio",
            observed.sequential_critical_path_ratio if observed else None,
            self._max_sequential_critical_path_ratio,
        )

        if self._require_deterministic_bypass:
            if observed is None or observed.known_intent is None:
                violations.append("known_intent_missing")
            elif observed.known_intent and observed.deterministic_bypass_used is not True:
                violations.append("deterministic_bypass_missing")

        passed = not violations
        return _result(
            case_id=case.case_id,
            evaluator=self.name,
            score_name="architecture_efficiency",
            passed=passed,
            started=started,
            reason=(
                "trajectory satisfied architecture efficiency policy"
                if passed
                else "trajectory violated architecture efficiency policy: " + ", ".join(violations)
            ),
            attributes={
                "violations": violations,
                "agent_hops": observed.agent_hops if observed else None,
                "max_agent_hops": self._max_agent_hops,
                "model_invocations": observed.model_invocations if observed else None,
                "max_model_invocations": self._max_model_invocations,
                "context_duplication_ratio": (
                    observed.context_duplication_ratio if observed else None
                ),
                "max_context_duplication_ratio": self._max_context_duplication_ratio,
                "inherited_context_growth_ratio": (
                    observed.inherited_context_growth_ratio if observed else None
                ),
                "max_inherited_context_growth_ratio": (self._max_inherited_context_growth_ratio),
                "tools_exposed": observed.tools_exposed if observed else None,
                "max_tools_exposed": self._max_tools_exposed,
                "tools_loaded": observed.tools_loaded if observed else None,
                "max_tools_loaded": self._max_tools_loaded,
                "tools_invoked": observed.tools_invoked if observed else None,
                "uninvoked_tools": uninvoked_tools,
                "max_uninvoked_tools": self._max_uninvoked_tools,
                "sequential_critical_path_ratio": (
                    observed.sequential_critical_path_ratio if observed else None
                ),
                "max_sequential_critical_path_ratio": (self._max_sequential_critical_path_ratio),
                "known_intent": observed.known_intent if observed else None,
                "deterministic_bypass_used": (
                    observed.deterministic_bypass_used if observed else None
                ),
                "deterministic_bypass_required": self._require_deterministic_bypass,
            },
        )


class RoutingBehaviorEvaluator:
    """Evaluate governed route selection/failover from normalized span evidence."""

    name = "routing_behavior"

    def __init__(
        self,
        *,
        allowed_targets: frozenset[str] | None = None,
        max_failed_targets: int = 0,
        require_routing_span: bool = True,
        require_semantic_span: bool = False,
        min_semantic_similarity: float | None = None,
        allowed_semantic_reasons: frozenset[str] | None = None,
    ) -> None:
        if max_failed_targets < 0:
            raise ValueError("max_failed_targets must be non-negative")
        if min_semantic_similarity is not None and not 0 <= min_semantic_similarity <= 1:
            raise ValueError("min_semantic_similarity must be between 0 and 1")
        self._allowed_targets = allowed_targets
        self._max_failed_targets = max_failed_targets
        self._require_routing_span = require_routing_span
        self._require_semantic_span = require_semantic_span
        self._min_semantic_similarity = min_semantic_similarity
        self._allowed_semantic_reasons = allowed_semantic_reasons

    def evaluate(
        self,
        case: EvaluationCase,
        evidence: TrajectoryEvidence,
    ) -> EvaluationResult:
        started = time.perf_counter()
        route_spans = tuple(span for span in evidence.spans if span.name == "routing.target")
        targets = tuple(
            str(span.attributes.get("target", ""))
            for span in route_spans
            if span.attributes.get("target")
        )
        failed = sum(span.status.value == "error" for span in route_spans)
        disallowed = sorted(
            {
                target
                for target in targets
                if self._allowed_targets is not None and target not in self._allowed_targets
            }
        )
        semantic_spans = tuple(span for span in evidence.spans if span.name == "routing.semantic")
        semantic = semantic_spans[-1].attributes if semantic_spans else {}
        expected_exemplar = case.attributes.get("expected_semantic_exemplar")
        expected_selected = case.attributes.get("expected_semantic_selected")
        similarity_threshold = case.attributes.get(
            "min_semantic_similarity",
            self._min_semantic_similarity,
        )
        similarity = semantic.get("similarity")
        try:
            similarity_value = float(similarity) if similarity is not None else None
        except (TypeError, ValueError):
            similarity_value = None
        selected_value = str(semantic.get("selected", "")).lower() == "true"
        expected_selected_value = (
            expected_selected
            if isinstance(expected_selected, bool)
            else str(expected_selected).lower() == "true"
        )
        semantic_reason = str(semantic.get("reason", ""))
        semantic_ok = (
            (bool(semantic_spans) or not self._require_semantic_span)
            and (expected_exemplar is None or semantic.get("exemplar_id") == expected_exemplar)
            and (expected_selected is None or selected_value is expected_selected_value)
            and (
                similarity_threshold is None
                or (
                    similarity_value is not None and similarity_value >= float(similarity_threshold)
                )
            )
            and (
                self._allowed_semantic_reasons is None
                or semantic_reason in self._allowed_semantic_reasons
            )
        )
        passed = (
            (bool(route_spans) or not self._require_routing_span)
            and failed <= self._max_failed_targets
            and not disallowed
            and semantic_ok
        )
        return _result(
            case_id=case.case_id,
            evaluator=self.name,
            score_name="routing_behavior",
            passed=passed,
            started=started,
            reason=(
                "routing trajectory satisfied target, failover, and semantic policy"
                if passed
                else "routing trajectory violated target, failover, or semantic policy"
            ),
            attributes={
                "targets": targets,
                "failed_targets": failed,
                "max_failed_targets": self._max_failed_targets,
                "disallowed_targets": disallowed,
                "semantic_span_present": bool(semantic_spans),
                "semantic_exemplar": semantic.get("exemplar_id"),
                "semantic_selected": selected_value if semantic_spans else None,
                "semantic_similarity": similarity_value,
                "semantic_reason": semantic_reason or None,
            },
        )
