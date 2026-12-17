"""Routing integration with canonical observability and cache telemetry.

Wraps an ``agentic_harness.shared.observability`` instrumentation (injected, or a defaulted one
scoped ``"agentic_harness.control_plane.routing"``) and exposes the hooks the engine calls: a run span,
routing/failover/degradation events, and — importantly — **prompt-cache-hit
capture**.

Cache hits: Amazon Bedrock returns ``cacheReadInputTokens`` /
``cacheWriteInputTokens`` in the Converse response ``usage`` block. This module
turns those into (a) an operation-span attribute set, (b) a structured
``llm_cache`` event, and (c) counter metrics (``cache.read_tokens``,
``cache.write_tokens``, ``cache.hits``) dimensioned by model + route + region —
which reach CloudWatch through the host's ``agentic_harness.shared.observability`` provider (OTEL
counters and/or EMF). This gives per-route, per-model cache attribution that the
native ``AWS/Bedrock`` cache-read metric alone cannot.

Everything is fail-open: telemetry never breaks a routed call.
"""

from __future__ import annotations

import logging
from collections.abc import Callable, Iterator
from contextlib import ExitStack, contextmanager, nullcontext
from functools import lru_cache
from typing import Any

from agentic_harness.control_plane.routing.plans.models import (
    CacheUsage,
    ComplexityRouteDecision,
    DeterministicRouteDecision,
    RouteTarget,
    SemanticRouteDecision,
)

logger = logging.getLogger(__name__)

_SCOPE = "agentic_harness.control_plane.routing"
_CACHE_READ_METRIC = "agentic.routing.cache.read_tokens"
_CACHE_WRITE_METRIC = "agentic.routing.cache.write_tokens"
_CACHE_HIT_METRIC = "agentic.routing.cache.hits"
_ROUTE_ATTEMPT_METRIC = "agentic.routing.attempts"
_ROUTE_OUTCOME_METRIC = "agentic.routing.outcomes"
_ROUTE_LATENCY_METRIC = "agentic.routing.target_latency"
_SEMANTIC_DECISION_METRIC = "agentic.routing.semantic.decisions"
_SEMANTIC_SIMILARITY_METRIC = "agentic.routing.semantic.similarity"
_COMPLEXITY_DECISION_METRIC = "agentic.routing.complexity.decisions"
_DETERMINISTIC_DECISION_METRIC = "agentic.routing.deterministic.decisions"

RoutingEvidenceSink = Callable[[Any], None]


@lru_cache(maxsize=1)
def _default_instrumentation():
    try:
        from agentic_harness.shared.observability import instrumentation

        return instrumentation(_SCOPE)
    except Exception:  # noqa: BLE001 - telemetry optional
        return None


@lru_cache(maxsize=1)
def _cache_metric_defs():
    """Cached MetricDefinitions allowing model+route+region dims (or None)."""
    try:
        from agentic_harness.shared.observability import MetricDefinition, MetricKind

        dims = frozenset({"model", "route", "region"})
        return {
            _CACHE_READ_METRIC: MetricDefinition(
                name=_CACHE_READ_METRIC,
                kind=MetricKind.COUNTER,
                unit="1",
                description="LLM prompt-cache read (hit) input tokens",
                allowed_dimensions=dims,
            ),
            _CACHE_WRITE_METRIC: MetricDefinition(
                name=_CACHE_WRITE_METRIC,
                kind=MetricKind.COUNTER,
                unit="1",
                description="LLM prompt-cache write input tokens",
                allowed_dimensions=dims,
            ),
            _CACHE_HIT_METRIC: MetricDefinition(
                name=_CACHE_HIT_METRIC,
                kind=MetricKind.COUNTER,
                unit="1",
                description="LLM prompt-cache hits",
                allowed_dimensions=dims,
            ),
        }
    except Exception:  # noqa: BLE001
        return None


@lru_cache(maxsize=1)
def _route_metric_defs():
    """Bounded routing metric definitions (no request/user/session dimensions)."""
    try:
        from agentic_harness.shared.observability import MetricDefinition, MetricKind

        target_dims = frozenset({"provider", "route", "region", "outcome"})
        return {
            _ROUTE_ATTEMPT_METRIC: MetricDefinition(
                name=_ROUTE_ATTEMPT_METRIC,
                kind=MetricKind.COUNTER,
                unit="1",
                description="Governed model-routing target attempts",
                allowed_dimensions=target_dims,
            ),
            _ROUTE_OUTCOME_METRIC: MetricDefinition(
                name=_ROUTE_OUTCOME_METRIC,
                kind=MetricKind.COUNTER,
                unit="1",
                description="Governed model-routing outcomes",
                allowed_dimensions=target_dims,
            ),
            _ROUTE_LATENCY_METRIC: MetricDefinition(
                name=_ROUTE_LATENCY_METRIC,
                kind=MetricKind.HISTOGRAM,
                unit="ms",
                description="Selected-target routing latency",
                allowed_dimensions=target_dims,
            ),
            _SEMANTIC_DECISION_METRIC: MetricDefinition(
                name=_SEMANTIC_DECISION_METRIC,
                kind=MetricKind.COUNTER,
                unit="1",
                description="Content-free semantic-routing decisions",
                allowed_dimensions=frozenset({"mode", "reason", "selected"}),
            ),
            _SEMANTIC_SIMILARITY_METRIC: MetricDefinition(
                name=_SEMANTIC_SIMILARITY_METRIC,
                kind=MetricKind.HISTOGRAM,
                unit="1",
                description="Semantic-routing nearest-exemplar similarity",
                allowed_dimensions=frozenset({"mode", "reason", "selected"}),
            ),
            _COMPLEXITY_DECISION_METRIC: MetricDefinition(
                name=_COMPLEXITY_DECISION_METRIC,
                kind=MetricKind.COUNTER,
                unit="1",
                description="Content-free versioned complexity-routing decisions",
                allowed_dimensions=frozenset({"mode", "reason", "selected", "tier"}),
            ),
            _DETERMINISTIC_DECISION_METRIC: MetricDefinition(
                name=_DETERMINISTIC_DECISION_METRIC,
                kind=MetricKind.COUNTER,
                unit="1",
                description="Content-free deterministic-routing decisions",
                allowed_dimensions=frozenset({"reason", "selected", "used_default"}),
            ),
        }
    except Exception:  # noqa: BLE001
        return None


class RoutingObservability:
    """Thin, fail-open facade over an ``agentic_harness.shared.observability`` instrumentation."""

    def __init__(
        self,
        instrumentation: Any | None = None,
        *,
        evidence_sink: RoutingEvidenceSink | None = None,
    ) -> None:
        self._inst = instrumentation
        self._evidence_sink = evidence_sink

    def bind_evidence_sink(self, sink: RoutingEvidenceSink) -> None:
        """Attach a host-owned sink when the facade was constructed separately."""

        self._evidence_sink = sink

    @property
    def _instrumentation(self):
        return self._inst if self._inst is not None else _default_instrumentation()

    def span(self, name: str, **attrs: Any):
        inst = self._instrumentation
        if inst is None:
            return nullcontext()
        try:
            return inst.span(name, attributes=attrs)
        except Exception:  # noqa: BLE001
            return nullcontext()

    def event(self, name: str, **attrs: Any) -> None:
        inst = self._instrumentation
        if inst is None:
            return
        try:
            inst.event(name, attributes=attrs)
        except Exception:  # noqa: BLE001
            pass

    @contextmanager
    def request_scope(self, request: Any) -> Iterator[None]:
        """Bind optional canonical journey and identity evidence for one route."""

        with ExitStack() as stack:
            try:
                from agentic_harness.shared.observability import (
                    identity_evidence_scope,
                    journey_scope,
                )

                # An absent override means "inherit the active request context",
                # not "erase the caller identity for nested routing spans".
                if request.identity_evidence is not None:
                    stack.enter_context(identity_evidence_scope(request.identity_evidence))
                if request.journey is not None:
                    stack.enter_context(journey_scope(request.journey))
            except Exception:  # noqa: BLE001 - scope integration is optional
                pass
            yield

    def evidence(
        self,
        event: str,
        request: Any,
        *,
        target: RouteTarget | None = None,
        outcome: str | None = None,
        decision_effect: str | None = None,
        attributes: dict[str, Any] | None = None,
    ) -> None:
        """Emit canonical, content-free routing evidence through an optional sink."""

        if self._evidence_sink is None or request.journey is None:
            return
        try:
            from agentic_harness.shared.observability import CanonicalEvidence

            identity = request.identity_evidence
            if identity is not None and target is not None:
                identity = identity.with_overrides(
                    target_ref=target.ref,
                    target_type="model",
                    contract_ref=target.contract_ref,
                )
            self._evidence_sink(
                CanonicalEvidence(
                    event=event,
                    journey=request.journey,
                    identity=identity,
                    enforcement_point="routing",
                    decision_effect=decision_effect,
                    outcome=outcome,
                    action="routing:select" if target is None else "routing:invoke",
                    resource_ref=target.ref if target is not None else None,
                    attributes=dict(attributes or {}),
                )
            )
        except Exception:  # noqa: BLE001 - evidence must never affect routing
            return

    def record_cache_usage(self, cache: CacheUsage, target: RouteTarget) -> None:
        """Emit cache-hit telemetry: span event + counter metrics (-> CloudWatch).

        Dimensioned by model + route + region so a dashboard/alarm can track
        cache-hit rate per model/route. No-op + never raises if telemetry is off.
        """
        dims = {"model": target.model_id, "route": target.name, "region": target.region}
        self.event(
            "llm_cache",
            cache_read_tokens=cache.read,
            cache_write_tokens=cache.write,
            cache_hit=cache.hit,
            cache_hit_ratio=round(cache.ratio, 4),
            **dims,
        )
        inst = self._instrumentation
        defs = _cache_metric_defs()
        if inst is None or defs is None:
            return
        try:
            if cache.read:
                inst.counter(defs[_CACHE_READ_METRIC], cache.read, attributes=dims)
            if cache.write:
                inst.counter(defs[_CACHE_WRITE_METRIC], cache.write, attributes=dims)
            if cache.hit:
                inst.counter(defs[_CACHE_HIT_METRIC], 1, attributes=dims)
        except Exception:  # noqa: BLE001 - metrics must not break the call
            logger.debug("cache metric emission skipped", exc_info=True)

    def record_target_attempt(
        self,
        target: RouteTarget,
        *,
        outcome: str,
        latency_ms: float,
    ) -> None:
        """Record low-cardinality attempt/outcome/latency metrics."""

        inst = self._instrumentation
        defs = _route_metric_defs()
        if inst is None or defs is None:
            return
        dims = {
            "provider": target.provider.value,
            "route": target.name,
            "region": target.region,
            "outcome": outcome,
        }
        try:
            inst.counter(defs[_ROUTE_ATTEMPT_METRIC], 1, attributes=dims)
            inst.counter(defs[_ROUTE_OUTCOME_METRIC], 1, attributes=dims)
            inst.histogram(defs[_ROUTE_LATENCY_METRIC], latency_ms, attributes=dims)
        except Exception:  # noqa: BLE001 - telemetry must remain fail-open
            logger.debug("routing metric emission skipped", exc_info=True)

    def record_semantic_decision(self, decision: SemanticRouteDecision) -> None:
        """Record a content-free semantic decision in the active end-to-end trace."""

        attrs = {
            "mode": decision.mode.value,
            "reason": decision.reason,
            "selected": str(decision.selected).lower(),
        }
        with self.span(
            "routing.semantic",
            exemplar_id=decision.exemplar_id or "",
            exemplar_set_ref=decision.exemplar_set_ref or "",
            similarity=decision.similarity if decision.similarity is not None else -1,
            target_count=len(decision.target_refs),
            **attrs,
        ):
            pass
        self.event(
            "routing_semantic_decision",
            exemplar_id=decision.exemplar_id or "",
            exemplar_set_ref=decision.exemplar_set_ref or "",
            similarity=decision.similarity if decision.similarity is not None else -1,
            target_count=len(decision.target_refs),
            **attrs,
        )
        inst = self._instrumentation
        defs = _route_metric_defs()
        if inst is None or defs is None:
            return
        try:
            inst.counter(defs[_SEMANTIC_DECISION_METRIC], 1, attributes=attrs)
            if decision.similarity is not None:
                inst.histogram(
                    defs[_SEMANTIC_SIMILARITY_METRIC],
                    decision.similarity,
                    attributes=attrs,
                )
        except Exception:  # noqa: BLE001 - telemetry must remain fail-open
            logger.debug("semantic routing metric emission skipped", exc_info=True)

    def record_deterministic_decision(self, decision: DeterministicRouteDecision) -> None:
        """Record bounded deterministic evidence in the active end-to-end trace."""

        attrs = {
            "reason": decision.reason,
            "selected": str(decision.selected).lower(),
            "used_default": str(decision.used_default).lower(),
        }
        evidence = {
            "rule_id": decision.rule_id or "",
            "plan_id": decision.plan_id,
            "plan_version": decision.plan_version,
            "target_count": len(decision.target_refs),
        }
        with self.span("routing.deterministic", **evidence, **attrs):
            pass
        self.event("routing_deterministic_decision", **evidence, **attrs)
        inst = self._instrumentation
        defs = _route_metric_defs()
        if inst is None or defs is None:
            return
        try:
            inst.counter(defs[_DETERMINISTIC_DECISION_METRIC], 1, attributes=attrs)
        except Exception:  # noqa: BLE001 - telemetry must remain fail-open
            logger.debug("deterministic routing metric emission skipped", exc_info=True)

    def record_complexity_decision(self, decision: ComplexityRouteDecision) -> None:
        """Record content-free, versioned complexity evidence in the active trace.

        Emits the bounded ``tier`` as a metric dimension and never the request
        text; safe for CloudWatch cardinality and for evaluation evidence.
        """
        attrs = {
            "mode": decision.mode.value,
            "reason": decision.reason,
            "selected": str(decision.selected).lower(),
            "tier": decision.tier.value if decision.tier is not None else "",
        }
        evidence = {
            "score": decision.score if decision.score is not None else -1,
            "confidence": decision.confidence if decision.confidence is not None else -1,
            "calculator_version": decision.calculator_version or "",
            "feature_policy_version": decision.feature_policy_version or "",
            "source": decision.source.value if decision.source is not None else "",
            "feature_tier": (
                decision.feature_tier.value if decision.feature_tier is not None else ""
            ),
            "feature_score": (decision.feature_score if decision.feature_score is not None else -1),
            "content_tier": (
                decision.content_tier.value if decision.content_tier is not None else ""
            ),
            "content_score": (decision.content_score if decision.content_score is not None else -1),
            "content_confidence": (
                decision.content_confidence if decision.content_confidence is not None else -1
            ),
            "content_analyzer_version": decision.content_analyzer_version or "",
        }
        with self.span(
            "routing.complexity",
            target_count=len(decision.target_refs),
            **evidence,
            **attrs,
        ):
            pass
        self.event(
            "routing_complexity_assessed",
            target_count=len(decision.target_refs),
            **evidence,
            **attrs,
        )
        inst = self._instrumentation
        defs = _route_metric_defs()
        if inst is None or defs is None:
            return
        try:
            inst.counter(defs[_COMPLEXITY_DECISION_METRIC], 1, attributes=attrs)
        except Exception:  # noqa: BLE001 - telemetry must remain fail-open
            logger.debug("complexity routing metric emission skipped", exc_info=True)
