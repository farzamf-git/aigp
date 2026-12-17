"""agentic_harness.control_plane.routing: routing planes + the resilience engine (failover/retry/break).

Routing offers synchronous and context-preserving async entrypoints. These tests exercise the planes
(deterministic rules + semantic nearest-exemplar), the resilience primitives
(retry classification/backoff, per-target circuit breaker, degradation), and the
:class:`RoutingEngine` that composes them — all with tiny in-memory fakes and
injected seams (``embed``, ``call``, ``clock``, instrumentation) so nothing
touches boto3 or a real provider.

Key engine semantics pinned here (read from engine.py):
- Failover eligibility: ``_invoke_target`` retries the SAME target only when the
  error is classified retryable. Provider/transport failures may fail over;
  identity, policy, contract, guardrail, registry, and validation failures do not.
- Passthrough: exceptions in ``passthrough=`` propagate unchanged — no retry, no
  failover, no degradation.
- Breaker key: ``provider:region:model_id`` (region/model isolation).
"""

from __future__ import annotations

import asyncio
import base64
import json
import random
from concurrent.futures import ThreadPoolExecutor
from contextlib import contextmanager

import pytest

from agentic_harness.control_plane.routing import (
    BreakerState,
    CacheUsage,
    CircuitBreaker,
    ComplexityRouteDecision,
    ComplexitySource,
    ComplexityTier,
    CompositeRouter,
    DegradationPolicy,
    DeterministicRouteDecision,
    DeterministicRouter,
    DeterministicRouteSelection,
    ExemplarSet,
    PersistentSemanticRouter,
    RetryPolicy,
    RouteChain,
    RouteExemplar,
    RouteExemplarDefinition,
    RouteOutcome,
    RouteProvider,
    RouteRequest,
    RouteTarget,
    RoutingEngine,
    RoutingGovernance,
    Rule,
    SemanticRouteDecision,
    SemanticRouteMatch,
    SemanticRouter,
    SemanticRoutingMode,
    apply_inference_target,
    apply_target,
    extract_cache_usage,
    gateway_inference_definition,
    is_retryable,
    make_interceptor_handler,
    model_target_manifest,
    request_from_event,
)
from agentic_harness.control_plane.routing.errors import (
    ChainExhaustedError,
    NoRouteError,
    RoutePlanValidationError,
)
from agentic_harness.control_plane.routing.failover import FailoverPolicy, FailureDisposition
from agentic_harness.governance.health import HealthGateDecision, HealthStatus


# --------------------------------------------------------------------------- #
# Helpers / fakes
# --------------------------------------------------------------------------- #
def _target(name: str, model_id: str, *, region: str = "us-east-1") -> RouteTarget:
    return RouteTarget(name=name, model_id=model_id, region=region)


def _named_exc(name: str, base: type[BaseException] = Exception) -> BaseException:
    """Build an exception instance whose class ``__name__`` is ``name``."""
    return type(name, (base,), {})("boom")


class _RecordingInstrumentation:
    """Fake ``agentic_harness.shared.observability`` seam: records spans, events, counters."""

    def __init__(self) -> None:
        self.spans: list[tuple[str, dict]] = []
        self.events: list[tuple[str, dict]] = []
        self.counters: list[tuple[str, float, dict]] = []

    @contextmanager
    def span(self, name, attributes=None):
        self.spans.append((name, dict(attributes or {})))
        yield

    def event(self, name, attributes=None):
        self.events.append((name, dict(attributes or {})))

    def counter(self, definition, value, attributes=None):
        # RoutingObservability passes a MetricDefinition-like object with .name.
        name = getattr(definition, "name", str(definition))
        self.counters.append((name, value, dict(attributes or {})))

    def histogram(self, definition, value, attributes=None):
        return None


# --------------------------------------------------------------------------- #
# DeterministicRouter
# --------------------------------------------------------------------------- #
class TestDeterministicRouter:
    def test_first_matching_rule_wins(self):
        t_a = _target("a", "model-a")
        t_b = _target("b", "model-b")
        router = DeterministicRouter(
            [
                Rule(match=lambda r: r.task == "score", targets=(t_a,), name="score"),
                # A second rule that would also match 'score' — must not win.
                Rule(match=lambda r: True, targets=(t_b,), name="catch-all"),
            ]
        )
        chain = router.route(RouteRequest(task="score"))
        assert chain == RouteChain(targets=(t_a,))

    def test_default_chain_used_when_no_rule_matches(self):
        t_def = _target("d", "model-default")
        router = DeterministicRouter(
            [Rule(match=lambda r: r.task == "never", targets=(_target("x", "mx"),))],
            default=(t_def,),
        )
        chain = router.route(RouteRequest(task="anything"))
        assert chain == RouteChain(targets=(t_def,))

    def test_returns_none_when_no_match_and_no_default(self):
        router = DeterministicRouter(
            [Rule(match=lambda r: r.task == "never", targets=(_target("x", "mx"),))]
        )
        assert router.route(RouteRequest(task="other")) is None

    def test_bad_predicate_fails_closed_with_bounded_evidence(self):
        def _boom(_r):
            raise ValueError("bad predicate")

        t_ok = _target("ok", "model-ok")
        decisions = []
        router = DeterministicRouter(
            [
                Rule(match=_boom, targets=(_target("x", "mx"),), name="broken-rule"),
                Rule(match=lambda r: True, targets=(t_ok,)),
            ],
            decision_hook=decisions.append,
        )
        with pytest.raises(RoutePlanValidationError, match="failed evaluation"):
            router.route(RouteRequest())
        assert decisions == [
            DeterministicRouteDecision(
                reason="rule-evaluation-error",
                selected=False,
                rule_id="broken-rule",
                plan_id="default",
                plan_version="v1",
            )
        ]

    # -- route_explained: same selection, plus which rule decided it -------- #
    def test_explained_reports_matched_rule_name_and_index(self):
        t_a = _target("a", "model-a")
        t_b = _target("b", "model-b")
        router = DeterministicRouter(
            [
                Rule(match=lambda r: r.task == "never", targets=(t_b,), name="first"),
                Rule(match=lambda r: r.task == "score", targets=(t_a,), name="score"),
            ]
        )
        decision = router.route_explained(RouteRequest(task="score"))
        assert isinstance(decision, DeterministicRouteSelection)
        assert decision.chain == RouteChain(targets=(t_a,))
        assert decision.decision.reason == "rule-match"
        assert decision.decision.target_refs == (t_a.ref,)
        assert decision.matched_rule == "score"
        assert decision.matched_index == 1
        assert decision.used_default is False

    def test_explained_marks_default_fallthrough(self):
        t_def = _target("d", "model-default")
        router = DeterministicRouter(
            [Rule(match=lambda r: r.task == "never", targets=(_target("x", "mx"),))],
            default=(t_def,),
        )
        decision = router.route_explained(RouteRequest(task="anything"))
        assert decision is not None
        assert decision.chain == RouteChain(targets=(t_def,))
        assert decision.matched_rule is None
        assert decision.matched_index is None
        assert decision.used_default is True

    def test_explained_returns_none_when_no_match_and_no_default(self):
        router = DeterministicRouter(
            [Rule(match=lambda r: r.task == "never", targets=(_target("x", "mx"),))]
        )
        assert router.route_explained(RouteRequest(task="other")) is None

    def test_explained_assigns_bounded_id_to_unnamed_rule(self):
        t_ok = _target("ok", "model-ok")
        router = DeterministicRouter([Rule(match=lambda r: True, targets=(t_ok,))])
        decision = router.route_explained(RouteRequest())
        assert decision is not None
        assert decision.matched_rule is None
        assert decision.decision.rule_id == "rule-0"
        assert decision.matched_index == 0
        assert decision.used_default is False

    def test_route_and_route_explained_select_the_same_chain(self):
        t_a = _target("a", "model-a")
        t_def = _target("d", "model-default")
        router = DeterministicRouter(
            [Rule(match=lambda r: r.task == "score", targets=(t_a,), name="score")],
            default=(t_def,),
        )
        for request in (RouteRequest(task="score"), RouteRequest(task="other")):
            explained = router.route_explained(request)
            assert explained is not None
            assert router.route(request) == explained.chain

    def test_decision_hook_is_fail_open(self):
        target = _target("ok", "model-ok")

        def broken_hook(_decision):
            raise RuntimeError("telemetry")

        router = DeterministicRouter(
            [Rule(match=lambda _request: True, targets=(target,), name="ok")],
            decision_hook=broken_hook,
        )
        assert router.route(RouteRequest()) == RouteChain(targets=(target,))


# --------------------------------------------------------------------------- #
# SemanticRouter
# --------------------------------------------------------------------------- #
class TestSemanticRouter:
    def _one_hot_embed(self, calls: list[str]):
        """One-hot embedder over a fixed vocabulary => deterministic cosine.

        Known strings map to distinct basis vectors (cosine 1.0 for equal text,
        0.0 for different). Records every text embedded so we can assert laziness.
        """
        vocab = {"refund": 0, "billing": 1, "weather": 2, "unknown": 3}

        def embed(text: str) -> list[float]:
            calls.append(text)
            vec = [0.0, 0.0, 0.0, 0.0]
            vec[vocab.get(text, 3)] = 1.0
            return vec

        return embed

    def test_matches_exemplar_and_routes_to_its_chain(self):
        calls: list[str] = []
        t_refund = _target("refund", "model-refund")
        router = SemanticRouter(
            [RouteExemplar(text="refund", targets=(t_refund,))],
            embed=self._one_hot_embed(calls),
            threshold=0.6,
        )
        chain = router.route(RouteRequest(text="refund"))
        assert chain == RouteChain(targets=(t_refund,))

    def test_below_threshold_returns_none(self):
        calls: list[str] = []
        router = SemanticRouter(
            [RouteExemplar(text="refund", targets=(_target("refund", "m"),))],
            embed=self._one_hot_embed(calls),
            threshold=0.6,
        )
        # 'weather' is orthogonal to 'refund' (cosine 0.0 < threshold) -> None.
        assert router.route(RouteRequest(text="weather")) is None

    def test_exemplars_embedded_lazily_on_first_route(self):
        calls: list[str] = []
        router = SemanticRouter(
            [
                RouteExemplar(text="refund", targets=(_target("refund", "m1"),)),
                RouteExemplar(text="billing", targets=(_target("billing", "m2"),)),
            ],
            embed=self._one_hot_embed(calls),
            threshold=0.6,
        )
        # No embedding until the first route() call.
        assert calls == []

        router.route(RouteRequest(text="refund"))
        # First route embeds both exemplars (lazy) + the query text.
        assert "refund" in calls and "billing" in calls
        first_count = len(calls)

        # A second route embeds only the new query — exemplars stay cached.
        router.route(RouteRequest(text="billing"))
        assert len(calls) == first_count + 1

    def test_no_text_or_no_exemplars_returns_none(self):
        calls: list[str] = []
        router = SemanticRouter(
            [RouteExemplar(text="refund", targets=(_target("refund", "m"),))],
            embed=self._one_hot_embed(calls),
        )
        assert router.route(RouteRequest(text=None)) is None
        empty = SemanticRouter([], embed=self._one_hot_embed(calls))
        assert empty.route(RouteRequest(text="refund")) is None

    def test_lazy_exemplar_embedding_is_thread_safe(self):
        calls: list[str] = []
        router = SemanticRouter(
            [
                RouteExemplar(text="refund", targets=(_target("refund", "m1"),)),
                RouteExemplar(text="billing", targets=(_target("billing", "m2"),)),
            ],
            embed=self._one_hot_embed(calls),
        )
        with ThreadPoolExecutor(max_workers=8) as pool:
            list(pool.map(lambda _: router.route(RouteRequest(text="refund")), range(16)))
        assert calls.count("billing") == 1
        # One exemplar embedding plus one query per invocation shares the same text.
        assert calls.count("refund") == 17


class TestPersistentSemanticRouter:
    def _set(self, target: RouteTarget) -> ExemplarSet:
        return ExemplarSet(
            set_id="consumer-routing",
            version="v1",
            plan_id="consumer-plan",
            plan_version="v3",
            embedding_model="titan-v2",
            dimensions=2,
            exemplars=(
                RouteExemplarDefinition(
                    exemplar_id="affordability",
                    text="assess affordability",
                    target_refs=(target.ref,),
                ),
            ),
        )

    def test_persistent_match_resolves_only_active_target_references(self):
        target = _target("assessment", "model-assessment")
        exemplar_set = self._set(target)

        class Store:
            def lookup(self, selected_set, embedding, *, threshold, top_k):
                assert selected_set is exemplar_set
                assert embedding == (0.2, 0.8)
                assert (threshold, top_k) == (0.7, 1)
                return SemanticRouteMatch(
                    exemplar_id="affordability",
                    exemplar_set_ref=exemplar_set.ref,
                    target_refs=(target.ref,),
                    similarity=0.91,
                )

        decisions = []
        router = PersistentSemanticRouter(
            exemplar_set,
            (target,),
            embed=lambda _text: (0.2, 0.8),
            store=Store(),
            mode=SemanticRoutingMode.SERVE,
            threshold=0.7,
            decision_hook=decisions.append,
        )

        chain = router.route(RouteRequest(text="Can this applicant afford the loan?"))

        assert chain == RouteChain(
            targets=(target,),
            plan_id="consumer-plan",
            plan_version="v3",
        )
        assert decisions[-1].selected is True
        assert decisions[-1].exemplar_id == "affordability"

    def test_shadow_match_records_but_does_not_select(self):
        target = _target("assessment", "model-assessment")
        exemplar_set = self._set(target)

        class Store:
            def lookup(self, *_args, **_kwargs):
                return SemanticRouteMatch(
                    exemplar_id="affordability",
                    exemplar_set_ref=exemplar_set.ref,
                    target_refs=(target.ref,),
                    similarity=0.91,
                )

        decisions = []
        router = PersistentSemanticRouter(
            exemplar_set,
            (target,),
            embed=lambda _text: (0.2, 0.8),
            store=Store(),
            mode=SemanticRoutingMode.SHADOW,
            decision_hook=decisions.append,
        )

        assert router.route(RouteRequest(text="affordability")) is None
        assert decisions[-1].reason == "shadow-match"
        assert decisions[-1].selected is False

    def test_unknown_cached_target_reference_fails_closed(self):
        target = _target("assessment", "model-assessment")
        exemplar_set = self._set(target)

        class Store:
            def lookup(self, *_args, **_kwargs):
                return SemanticRouteMatch(
                    exemplar_id="affordability",
                    exemplar_set_ref=exemplar_set.ref,
                    target_refs=("route-target:unapproved@v1",),
                    similarity=0.99,
                )

        router = PersistentSemanticRouter(
            exemplar_set,
            (target,),
            embed=lambda _text: (0.2, 0.8),
            store=Store(),
            mode=SemanticRoutingMode.SERVE,
        )

        with pytest.raises(RoutePlanValidationError, match="outside the active route plan"):
            router.route(RouteRequest(text="affordability"))


# --------------------------------------------------------------------------- #
# CompositeRouter
# --------------------------------------------------------------------------- #
class TestCompositeRouter:
    def test_deterministic_declines_then_semantic_matches(self):
        calls: list[str] = []
        vocab = {"refund": 0}

        def embed(text: str) -> list[float]:
            calls.append(text)
            vec = [0.0, 0.0]
            vec[vocab.get(text, 1)] = 1.0
            return vec

        t_sem = _target("sem", "model-sem")
        deterministic = DeterministicRouter(
            [Rule(match=lambda r: r.task == "never", targets=(_target("x", "mx"),))]
        )
        semantic = SemanticRouter(
            [RouteExemplar(text="refund", targets=(t_sem,))], embed=embed, threshold=0.6
        )
        composite = CompositeRouter([deterministic, semantic])

        chain = composite.route(RouteRequest(task="other", text="refund"))
        assert chain == RouteChain(targets=(t_sem,))

    def test_first_non_none_wins(self):
        t_det = _target("det", "model-det")
        deterministic = DeterministicRouter([Rule(match=lambda r: True, targets=(t_det,))])

        class _NeverCalled:
            def route(self, request):  # pragma: no cover - must not be reached
                raise AssertionError("second router should not be consulted")

        composite = CompositeRouter([deterministic, _NeverCalled()])
        assert composite.route(RouteRequest()) == RouteChain(targets=(t_det,))

    def test_all_decline_returns_none(self):
        d1 = DeterministicRouter([Rule(match=lambda r: False, targets=())])
        d2 = DeterministicRouter([Rule(match=lambda r: False, targets=())])
        assert CompositeRouter([d1, d2]).route(RouteRequest()) is None


# --------------------------------------------------------------------------- #
# RetryPolicy / is_retryable
# --------------------------------------------------------------------------- #
class TestRetryClassification:
    def test_is_retryable_true_for_throttling(self):
        assert is_retryable(_named_exc("ThrottlingException")) is True

    def test_is_retryable_false_for_validation(self):
        assert is_retryable(_named_exc("ValidationException")) is False

    def test_is_retryable_false_for_unknown_runtime_error(self):
        # RuntimeError is in neither set -> fail-safe default is NOT retryable.
        assert is_retryable(RuntimeError("nope")) is False

    def test_extra_retryable_opts_in_by_name(self):
        exc = _named_exc("MyCustomTransient")
        assert is_retryable(exc) is False
        assert is_retryable(exc, extra_retryable=frozenset({"MyCustomTransient"})) is True

    def test_should_retry_respects_max_attempts(self):
        policy = RetryPolicy(max_attempts=3)
        throttling = _named_exc("ThrottlingException")
        # Retryable + attempts remain -> True.
        assert policy.should_retry(throttling, attempt=1) is True
        assert policy.should_retry(throttling, attempt=2) is True
        # At the cap -> no more retries even for a retryable error.
        assert policy.should_retry(throttling, attempt=3) is False
        # Non-retryable is never retried, regardless of attempt.
        assert policy.should_retry(_named_exc("ValidationException"), attempt=1) is False

    def test_backoff_within_full_jitter_ceiling(self):
        policy = RetryPolicy(base_delay=0.2, max_delay=10.0)
        rng = random.Random(1234)
        for attempt in range(1, 8):
            ceiling = min(10.0, 0.2 * (2 ** (attempt - 1)))
            delay = policy.backoff(attempt, rng=rng)
            assert 0.0 <= delay <= ceiling

    def test_backoff_is_deterministic_for_seeded_rng(self):
        policy = RetryPolicy()
        d1 = policy.backoff(3, rng=random.Random(7))
        d2 = policy.backoff(3, rng=random.Random(7))
        assert d1 == d2

    def test_backoff_honors_bounded_gateway_retry_after(self):
        from agentic_harness.control_plane.gateway import GatewayThrottledError

        policy = RetryPolicy(max_delay=5)
        assert (
            policy.backoff_for(
                GatewayThrottledError("limited", retry_after_seconds=2),
                1,
            )
            == 2
        )
        assert (
            policy.backoff_for(
                GatewayThrottledError("limited", retry_after_seconds=30),
                1,
            )
            == 5
        )


# --------------------------------------------------------------------------- #
# CircuitBreaker
# --------------------------------------------------------------------------- #
class _FakeClock:
    """A controllable monotonic clock (callable returning the current time)."""

    def __init__(self, start: float = 0.0) -> None:
        self.now = start

    def __call__(self) -> float:
        return self.now

    def advance(self, seconds: float) -> None:
        self.now += seconds


class TestCircuitBreaker:
    def test_full_state_machine(self):
        clock = _FakeClock()
        breaker = CircuitBreaker(failure_threshold=2, reset_timeout=30.0, clock=clock)
        key = "bedrock:us-east-1:model-x"

        # Closed: calls flow.
        assert breaker.allow(key) is True
        assert breaker.state(key) is BreakerState.CLOSED

        # Consecutive failures up to the threshold open the breaker.
        breaker.record_failure(key)
        assert breaker.state(key) is BreakerState.CLOSED
        breaker.record_failure(key)
        assert breaker.state(key) is BreakerState.OPEN

        # Open: calls are rejected until reset_timeout elapses.
        assert breaker.allow(key) is False
        clock.advance(10.0)
        assert breaker.allow(key) is False

        # After reset_timeout -> half-open, and the trial is allowed.
        clock.advance(20.0)  # total 30s elapsed since open
        assert breaker.allow(key) is True
        assert breaker.state(key) is BreakerState.HALF_OPEN

        # Success in half-open closes the breaker and clears failures.
        breaker.record_success(key)
        assert breaker.state(key) is BreakerState.CLOSED
        assert breaker.allow(key) is True

    def test_failure_in_half_open_reopens(self):
        clock = _FakeClock()
        breaker = CircuitBreaker(failure_threshold=1, reset_timeout=5.0, clock=clock)
        key = "bedrock:us-east-1:model-y"

        breaker.record_failure(key)  # threshold=1 -> opens immediately
        assert breaker.state(key) is BreakerState.OPEN
        assert breaker.allow(key) is False

        clock.advance(5.0)
        assert breaker.allow(key) is True  # half-open trial
        assert breaker.state(key) is BreakerState.HALF_OPEN

        # A failure during the trial re-opens the breaker (opened_at reset to now).
        breaker.record_failure(key)
        assert breaker.state(key) is BreakerState.OPEN
        assert breaker.allow(key) is False

    def test_half_open_allows_exactly_one_in_flight_probe(self):
        clock = _FakeClock()
        breaker = CircuitBreaker(failure_threshold=1, reset_timeout=5.0, clock=clock)
        key = "gateway:us-east-1:model-z"
        breaker.record_failure(key)
        clock.advance(5.0)

        assert breaker.allow(key) is True
        assert breaker.state(key) is BreakerState.HALF_OPEN
        assert breaker.allow(key) is False

        breaker.record_success(key)
        assert breaker.allow(key) is True

    def test_terminal_probe_can_be_released_without_counting_failure(self):
        clock = _FakeClock()
        breaker = CircuitBreaker(failure_threshold=1, reset_timeout=5.0, clock=clock)
        key = "gateway:us-east-1:model-neutral"
        breaker.record_failure(key)
        clock.advance(5.0)
        assert breaker.allow(key) is True

        breaker.record_neutral(key)
        assert breaker.state(key) is BreakerState.OPEN
        assert breaker.allow(key) is False

    def test_keys_are_isolated(self):
        clock = _FakeClock()
        breaker = CircuitBreaker(failure_threshold=1, reset_timeout=5.0, clock=clock)
        breaker.record_failure("bedrock:us-east-1:model-a")
        # One key open must not affect a different key.
        assert breaker.allow("bedrock:us-east-1:model-a") is False
        assert breaker.allow("bedrock:us-west-2:model-a") is True


# --------------------------------------------------------------------------- #
# DegradationPolicy
# --------------------------------------------------------------------------- #
class TestDegradationPolicy:
    def test_fallback_payload_wrapped_as_degraded_response(self):
        policy = DegradationPolicy(lambda req, err: {"answer": "canned"}, reason="fallback")
        resp = policy.degrade(RouteRequest(), RuntimeError("boom"))
        assert resp is not None
        assert resp.payload == {"answer": "canned"}
        assert resp.reason == "fallback"

    def test_no_fallback_declines(self):
        assert DegradationPolicy().degrade(RouteRequest(), None) is None

    def test_fallback_returning_none_declines(self):
        policy = DegradationPolicy(lambda req, err: None)
        assert policy.degrade(RouteRequest(), None) is None


# --------------------------------------------------------------------------- #
# extract_cache_usage
# --------------------------------------------------------------------------- #
class TestExtractCacheUsage:
    def test_reads_cache_fields_and_ratio(self):
        response = {
            "usage": {
                "cacheReadInputTokens": 30,
                "cacheWriteInputTokens": 5,
                "inputTokens": 10,
            }
        }
        cache = extract_cache_usage(response)
        assert cache.read == 30
        assert cache.write == 5
        assert cache.input_tokens == 10
        assert cache.hit is True
        # ratio = read / (read + input) = 30 / 40
        assert cache.ratio == pytest.approx(30 / 40)

    def test_missing_usage_yields_zeros_and_no_hit(self):
        cache = extract_cache_usage({})
        assert (cache.read, cache.write, cache.input_tokens) == (0, 0, 0)
        assert cache.hit is False
        assert cache.ratio == 0.0

    def test_non_dict_response_is_safe(self):
        cache = extract_cache_usage("not-a-dict")
        assert cache == CacheUsage()


# --------------------------------------------------------------------------- #
# RoutingEngine.invoke
# --------------------------------------------------------------------------- #
class _SingleTargetRouter:
    """A router that always returns a fixed single-target chain."""

    def __init__(self, *targets: RouteTarget) -> None:
        self._chain = RouteChain(targets=tuple(targets))

    def route(self, request):
        return self._chain


class TestRoutingEngineInvoke:
    def test_async_entrypoint_preserves_context_and_returns_result(self):
        target = _target("primary", "model-primary")

        async def run():
            return await RoutingEngine(_SingleTargetRouter(target)).invoke_async(
                RouteRequest(),
                lambda selected, _kwargs: {"target": selected.name},
            )

        result = asyncio.run(run())
        assert result.target == target
        assert result.response == {"target": "primary"}

    def test_production_governance_requires_explicit_boundaries(self):
        with pytest.raises(ValueError, match="production routing governance requires"):
            RoutingGovernance(enforced=True)

    def test_health_gate_blocks_unhealthy_target_and_fails_over(self):
        first = _target("first", "model-first")
        second = _target("second", "model-second")
        seen: list[str] = []

        def gate(target):
            blocked = target is first
            return HealthGateDecision(
                allowed=not blocked,
                status=HealthStatus.UNHEALTHY if blocked else HealthStatus.HEALTHY,
                reason="probe-unhealthy" if blocked else "healthy",
            )

        engine = RoutingEngine(_SingleTargetRouter(first, second), health_gate=gate)
        result = engine.invoke(
            RouteRequest(),
            lambda target, _kwargs: seen.append(target.name) or {"ok": True},
        )
        assert result.target == second
        assert result.outcome is RouteOutcome.FAILED_OVER
        assert seen == ["second"]

    def test_route_outcome_is_reported_to_health_feedback(self):
        target = _target("primary", "model-primary")
        feedback = []
        engine = RoutingEngine(
            _SingleTargetRouter(target),
            health_feedback=lambda target, healthy, reason: feedback.append(
                (target.name, healthy, reason)
            ),
        )
        engine.invoke(RouteRequest(), lambda _target, _kwargs: {"ok": True})
        assert feedback == [("primary", True, "OK")]

    def test_happy_path_single_target_reports_cache_hit(self):
        target = _target("primary", "model-primary")
        engine = RoutingEngine(_SingleTargetRouter(target))

        def call(_target, _kwargs):
            return {"usage": {"inputTokens": 10, "cacheReadInputTokens": 7}}

        result = engine.invoke(RouteRequest(agent="a", task="t"), call)
        assert result.outcome is RouteOutcome.OK
        assert result.target == target
        assert result.attempts == 1
        assert result.cache is not None
        assert result.cache.hit is True
        assert result.cache.read == 7

    def test_failover_on_unknown_error_advances_to_next_target(self):
        first = _target("first", "model-first")
        second = _target("second", "model-second")
        engine = RoutingEngine(_SingleTargetRouter(first, second))
        seen: list[str] = []

        def call(target, _kwargs):
            seen.append(target.name)
            if target is first:
                # Unknown error -> not retried on the same target -> failover.
                raise RuntimeError("primary down")
            return {"usage": {"inputTokens": 3}}

        result = engine.invoke(RouteRequest(), call)
        assert result.outcome is RouteOutcome.FAILED_OVER
        assert result.target == second
        assert result.attempts >= 2
        assert seen == ["first", "second"]

    def test_failover_on_retryable_error_after_retries(self):
        first = _target("first", "model-first")
        second = _target("second", "model-second")
        # max_attempts=2 so the retryable first target is retried once then failed over.
        engine = RoutingEngine(
            _SingleTargetRouter(first, second),
            retry_policy=RetryPolicy(max_attempts=2, base_delay=0.0, max_delay=0.0),
        )
        seen: list[str] = []

        def call(target, _kwargs):
            seen.append(target.name)
            if target is first:
                raise _named_exc("ThrottlingException")
            return {"usage": {"inputTokens": 1}}

        result = engine.invoke(RouteRequest(), call)
        assert result.outcome is RouteOutcome.FAILED_OVER
        assert result.target == second
        # first retried once (2 calls) then second succeeded.
        assert seen == ["first", "first", "second"]

    def test_gateway_throttle_retries_same_target_but_never_bypasses_quota(self):
        from agentic_harness.control_plane.gateway import GatewayThrottledError

        first = _target("first", "model-first")
        second = _target("second", "model-second")
        calls: list[str] = []
        sleeps: list[float] = []
        engine = RoutingEngine(
            _SingleTargetRouter(first, second),
            retry_policy=RetryPolicy(max_attempts=2),
            sleeper=sleeps.append,
        )

        def call(target, _kwargs):
            calls.append(target.name)
            raise GatewayThrottledError("quota", retry_after_seconds=0.25)

        with pytest.raises(GatewayThrottledError):
            engine.invoke(RouteRequest(), call)

        assert calls == ["first", "first"]
        assert sleeps == [0.25]

    def test_no_route_raises(self):
        class _NoOpinion:
            def route(self, request):
                return None

        with pytest.raises(NoRouteError):
            RoutingEngine(_NoOpinion()).invoke(RouteRequest(), lambda t, k: None)

    def test_passthrough_error_propagates_unchanged(self):
        class MyOutcomeError(Exception):
            pass

        first = _target("first", "model-first")
        second = _target("second", "model-second")
        engine = RoutingEngine(_SingleTargetRouter(first, second), passthrough=(MyOutcomeError,))
        seen: list[str] = []

        def call(target, _kwargs):
            seen.append(target.name)
            raise MyOutcomeError("guardrail intervention")

        with pytest.raises(MyOutcomeError):
            engine.invoke(RouteRequest(), call)
        # No failover, no ChainExhaustedError: only the first target was tried.
        assert seen == ["first"]

    def test_exhaustion_without_degradation_raises_chain_exhausted(self):
        first = _target("first", "model-first")
        second = _target("second", "model-second")
        engine = RoutingEngine(_SingleTargetRouter(first, second))

        def call(_target, _kwargs):
            raise RuntimeError("always down")

        with pytest.raises(ChainExhaustedError) as exc_info:
            engine.invoke(RouteRequest(), call)
        assert exc_info.value.attempts >= 2

    def test_exhaustion_with_degradation_returns_degraded_response(self):
        first = _target("first", "model-first")
        second = _target("second", "model-second")
        engine = RoutingEngine(
            _SingleTargetRouter(first, second),
            degradation=DegradationPolicy(
                lambda req, err: {"answer": "escalate-to-human"}, reason="all_failed"
            ),
        )

        def call(_target, _kwargs):
            raise RuntimeError("always down")

        result = engine.invoke(RouteRequest(), call)
        assert result.outcome is RouteOutcome.DEGRADED
        assert result.response is not None
        assert result.response.payload == {"answer": "escalate-to-human"}
        assert result.response.reason == "all_failed"
        assert result.reason == "all_failed"

    def test_open_circuit_skips_target_and_fails_over(self):
        first = _target("first", "model-first")
        second = _target("second", "model-second")
        # failure_threshold=1 -> the first failure opens 'first' breaker for a long time.
        breaker = CircuitBreaker(failure_threshold=1, reset_timeout=10_000.0)
        engine = RoutingEngine(_SingleTargetRouter(first, second), circuit_breaker=breaker)
        seen: list[str] = []

        def call(target, _kwargs):
            seen.append(target.name)
            if target is first:
                raise RuntimeError("first down")
            return {"usage": {"inputTokens": 1}}

        # First invoke: 'first' fails (opens breaker) then fails over to 'second'.
        first_result = engine.invoke(RouteRequest(), call)
        assert first_result.outcome is RouteOutcome.FAILED_OVER
        assert first_result.target == second

        seen.clear()
        # Second invoke: 'first' breaker is open -> skipped entirely -> 'second' only.
        second_result = engine.invoke(RouteRequest(), call)
        assert second_result.target == second
        assert seen == ["second"]

    def test_observability_span_event_and_cache_metric_emitted(self):
        target = _target("primary", "model-primary")
        inst = _RecordingInstrumentation()
        engine = RoutingEngine(_SingleTargetRouter(target), observability=inst)

        def call(_target, _kwargs):
            return {"usage": {"inputTokens": 10, "cacheReadInputTokens": 7}}

        engine.invoke(RouteRequest(agent="a", task="t"), call)

        span_names = [name for name, _ in inst.spans]
        assert "routing.invoke" in span_names

        event_names = [name for name, _ in inst.events]
        assert "routing_target_ok" in event_names
        # A cache hit (read>0) emits the hit counter metric.
        metric_names = [name for name, _, _ in inst.counters]
        assert any("cache.hits" in name for name in metric_names)

    def test_observability_none_does_not_crash(self):
        target = _target("primary", "model-primary")
        engine = RoutingEngine(_SingleTargetRouter(target), observability=None)

        def call(_target, _kwargs):
            return {"usage": {"inputTokens": 4}}

        result = engine.invoke(RouteRequest(), call)
        assert result.outcome is RouteOutcome.OK

    def test_deterministic_decision_emits_bounded_evaluation_span(self):
        inst = _RecordingInstrumentation()
        from agentic_harness.control_plane.routing import RoutingObservability

        RoutingObservability(inst).record_deterministic_decision(
            DeterministicRouteDecision(
                reason="rule-match",
                selected=True,
                rule_id="consumer-default",
                plan_id="consumer-routing",
                plan_version="v3",
                target_refs=("route-target:primary@v1",),
            )
        )

        assert any(
            name == "routing.deterministic"
            and attrs["rule_id"] == "consumer-default"
            and attrs["target_count"] == 1
            for name, attrs in inst.spans
        )

    def test_semantic_decision_emits_normalized_evaluation_span(self):
        inst = _RecordingInstrumentation()
        from agentic_harness.control_plane.routing import RoutingObservability

        RoutingObservability(inst).record_semantic_decision(
            SemanticRouteDecision(
                mode=SemanticRoutingMode.SERVE,
                reason="selected",
                selected=True,
                exemplar_id="affordability",
                exemplar_set_ref="route-exemplars:consumer@v1",
                similarity=0.91,
                target_refs=("route-target:primary@v1",),
            )
        )

        assert any(
            name == "routing.semantic"
            and attrs["exemplar_id"] == "affordability"
            and attrs["selected"] == "true"
            for name, attrs in inst.spans
        )

    def test_complexity_decision_emits_per_source_evidence(self):
        inst = _RecordingInstrumentation()
        from agentic_harness.control_plane.routing import RoutingObservability

        RoutingObservability(inst).record_complexity_decision(
            ComplexityRouteDecision(
                mode=SemanticRoutingMode.SHADOW,
                reason="shadow-match",
                tier=ComplexityTier.COMPLEX,
                score=0.91,
                confidence=0.88,
                calculator_version="complexity-v2",
                feature_policy_version="features-v3",
                source=ComplexitySource.MODEL_ASSISTED,
                feature_tier=ComplexityTier.MODERATE,
                feature_score=0.52,
                content_tier=ComplexityTier.COMPLEX,
                content_score=0.95,
                content_confidence=0.88,
                content_analyzer_version="content-v4",
                reason_codes=("deep-research",),
                content_reason_codes=("deep-research",),
            )
        )

        assert any(
            name == "routing.complexity"
            and attrs["feature_tier"] == "moderate"
            and attrs["content_tier"] == "complex"
            and attrs["content_analyzer_version"] == "content-v4"
            for name, attrs in inst.spans
        )

    def test_terminal_authorization_failure_never_fails_over(self):
        first = _target("first", "model-first")
        second = _target("second", "model-second")
        seen: list[str] = []

        AuthorizationDenied = type("AuthorizationDenied", (Exception,), {})

        def authorize(_request, target):
            seen.append(f"auth:{target.name}")
            raise AuthorizationDenied("denied")

        engine = RoutingEngine(
            _SingleTargetRouter(first, second),
            governance=RoutingGovernance(authorize=authorize),
        )
        with pytest.raises(AuthorizationDenied):
            engine.invoke(RouteRequest(), lambda target, kwargs: None)
        assert seen == ["auth:first"]

    @pytest.mark.parametrize(
        "base_name",
        [
            "IdentityError",
            "GuardrailViolation",
            "ContextLeakageError",
            "AgentCoreRegistryError",
        ],
    )
    def test_governance_base_classes_are_terminal(self, base_name):
        base = type(base_name, (RuntimeError,), {})
        concrete = type("ConcreteFailure", (base,), {})

        assert FailoverPolicy().classify(concrete("denied")) is FailureDisposition.TERMINAL

    def test_authorization_precedes_target_scoped_cache_hit(self):
        target = _target("primary", "model-primary")
        order: list[str] = []
        cached = {"output": {"message": {"content": [{"text": "cached"}]}}}

        def authorize(_request, selected):
            order.append(f"authorize:{selected.name}")

        def cache_lookup(_request, selected, kwargs):
            order.append(f"cache:{selected.name}:{kwargs['modelId']}")
            return cached

        engine = RoutingEngine(
            _SingleTargetRouter(target),
            governance=RoutingGovernance(
                authorize=authorize,
                cache_lookup=cache_lookup,
            ),
        )
        result = engine.invoke(
            RouteRequest(),
            lambda _target, _kwargs: pytest.fail("cache hit must avoid transport"),
        )
        assert result.response == cached
        assert order == ["authorize:primary", "cache:primary:model-primary"]

    def test_contract_validation_precedes_target_scoped_cache_hit(self):
        target = _target("primary", "model-primary")
        order: list[str] = []
        cached = {"output": {"message": {"content": [{"text": "cached"}]}}}

        engine = RoutingEngine(
            _SingleTargetRouter(target),
            governance=RoutingGovernance(
                authorize=lambda _request, _target: order.append("authorize"),
                validate_request=lambda _request, _target, _kwargs: order.append(
                    "validate-request"
                ),
                cache_lookup=lambda _request, _target, _kwargs: (
                    order.append("cache-lookup") or cached
                ),
                validate_response=lambda _request, _target, _response: order.append(
                    "validate-response"
                ),
            ),
        )
        result = engine.invoke(
            RouteRequest(),
            lambda _target, _kwargs: pytest.fail("cache hit must avoid transport"),
        )

        assert result.response == cached
        assert order == [
            "authorize",
            "validate-request",
            "cache-lookup",
            "validate-response",
        ]

    def test_route_selection_authorization_precedes_semantic_router_access(self):
        target = _target("primary", "model-primary")
        order: list[str] = []

        class Router:
            def route(self, _request):
                order.append("semantic-route")
                return RouteChain(targets=(target,))

        governance = RoutingGovernance(
            authorize_route_selection=lambda _request: order.append("authorize-selection"),
            authorize=lambda _request, _target: order.append("authorize-target"),
        )
        RoutingEngine(Router(), governance=governance).invoke(
            RouteRequest(text="assess affordability"),
            lambda _target, _kwargs: {"output": {}},
        )

        assert order == ["authorize-selection", "semantic-route", "authorize-target"]

    def test_plan_identity_propagates_to_result_and_spans(self):
        target = _target("primary", "model-primary")
        inst = _RecordingInstrumentation()

        class _Planned:
            def route(self, request):
                return RouteChain(
                    targets=(target,),
                    plan_id="consumer-route",
                    plan_version="v7",
                )

        result = RoutingEngine(_Planned(), observability=inst).invoke(
            RouteRequest(),
            lambda _target, _kwargs: {"output": {}},
        )
        assert (result.plan_id, result.plan_version) == ("consumer-route", "v7")
        assert any(
            name == "routing.invoke" and attrs["plan_id"] == "consumer-route"
            for name, attrs in inst.spans
        )

    def test_prompt_patch_cannot_override_selected_model(self):
        target = _target("primary", "model-primary")
        order: list[str] = []
        engine = RoutingEngine(
            _SingleTargetRouter(target),
            resolve_prompt=lambda _target: {
                "modelId": "model-attacker",
                "system": [{"text": "prompt"}],
            },
            governance=RoutingGovernance(
                authorize=lambda _request, _target: order.append("authorize"),
                cache_lookup=lambda *_args: order.append("cache") or None,
            ),
        )

        with pytest.raises(RoutePlanValidationError, match="cannot override"):
            engine.invoke(
                RouteRequest(),
                lambda _target, _kwargs: order.append("transport"),
            )

        assert order == []


class TestGovernedTargetIntegrations:
    def test_registry_manifest_uses_the_same_gateway_and_contract_definition(self):
        target = RouteTarget(
            name="primary",
            provider=RouteProvider.GATEWAY,
            model_id="model-primary",
            gateway_target_ref="gateway-target:model-primary@v2",
            registry_record="example-agent-llm",
            contract_ref="gateway-llm@v3",
        )
        manifest = model_target_manifest(target)
        assert manifest.name == "example-agent-llm"
        assert manifest.gateway_target_ref == "gateway-target:model-primary@v2"
        assert manifest.contract_ref == "gateway-llm@v3"
        assert manifest.payload["routeTargetRef"] == target.ref

    def test_gateway_definition_preserves_contract_and_target_refs(self):
        target = RouteTarget(
            name="primary",
            provider=RouteProvider.GATEWAY,
            model_id="model-primary",
            gateway_target_ref="gateway-target:model-primary@v2",
            registry_record="example-agent-llm",
            contract_ref="gateway-llm@v3",
            prompt_ref="prompt@v1",
            guardrail_ref="guardrail@v1",
            rate_limit_refs=("gateway-rate-limit:target@v1",),
        )
        definition = gateway_inference_definition(target, contract_source="consumer-agent")
        assert definition.ref == "gateway-target:model-primary@v2"
        assert definition.contract.ref == "gateway-llm@v3"
        assert definition.attributes["route_target_ref"] == target.ref
        assert definition.credentials.authentication.value == "gateway_iam_role"
        assert definition.governance.rate_limit_refs == ("gateway-rate-limit:target@v1",)

    def test_gateway_definition_rejects_unversioned_refs(self):
        target = RouteTarget(
            name="bad",
            provider=RouteProvider.GATEWAY,
            model_id="model",
            gateway_target_ref="gateway-target:model-primary",
            registry_record="bad",
            contract_ref="gateway-llm@v1",
        )
        with pytest.raises(RoutePlanValidationError):
            gateway_inference_definition(target)


# --------------------------------------------------------------------------- #
# interceptor
# --------------------------------------------------------------------------- #
class TestInterceptor:
    def test_handler_rewrites_gateway_request_to_target_model(self):
        target = _target("primary", "model-primary")
        router = DeterministicRouter([Rule(match=lambda r: True, targets=(target,))])
        handler = make_interceptor_handler(router)

        event = {"mcp": {"gatewayRequest": {"arguments": {"prompt": "hi"}}}}
        out = handler(event)

        assert out["interceptorOutputVersion"] == "1.0"
        transformed = out["mcp"]["transformedGatewayRequest"]
        assert transformed["arguments"]["model"] == target.model_id
        # The routing decision marker is recorded for observability.
        assert transformed["x-agentic-route"]["target"] == "primary"

    def test_handler_fails_closed_when_router_declines(self):
        router = DeterministicRouter([Rule(match=lambda r: False, targets=())])
        handler = make_interceptor_handler(router)

        with pytest.raises(NoRouteError):
            handler({"mcp": {"gatewayRequest": {"arguments": {"prompt": "hi"}}}})

    def test_http_handler_rewrites_selected_physical_gateway_target(self):
        target = RouteTarget(
            name="complex",
            model_id="model-complex",
            gateway_target_ref="gateway-target:model-complex@v1",
        )
        router = DeterministicRouter([Rule(match=lambda r: True, targets=(target,))])
        body = base64.b64encode(
            json.dumps(
                {"model": "requested", "messages": [{"role": "user", "content": "hi"}]}
            ).encode()
        ).decode()
        out = make_interceptor_handler(router)(
            {"http": {"gatewayRequest": {"body": body, "httpMethod": "POST"}}}
        )
        transformed = out["http"]["transformedGatewayRequest"]
        payload = json.loads(base64.b64decode(transformed["body"]))
        assert payload["model"] == "model-complex/model-complex"

    def test_http_fail_open_uses_empty_transform_contract(self):
        router = DeterministicRouter([Rule(match=lambda r: False, targets=())])
        out = make_interceptor_handler(router, fail_closed=False)(
            {"http": {"gatewayRequest": {"body": ""}}}
        )
        assert out == {"interceptorOutputVersion": "1.0", "http": {}}

    def test_http_handler_rejects_malformed_body(self):
        router = DeterministicRouter([])
        with pytest.raises(RoutePlanValidationError):
            make_interceptor_handler(router)({"http": {"gatewayRequest": {"body": "not-base64"}}})

    def test_apply_inference_target_requires_versioned_physical_target(self):
        body = base64.b64encode(json.dumps({"model": "old"}).encode()).decode()
        with pytest.raises(RoutePlanValidationError):
            apply_inference_target({"body": body}, _target("primary", "model-primary"))

    def test_handler_can_pass_through_only_when_explicitly_requested(self):
        router = DeterministicRouter([Rule(match=lambda r: False, targets=())])
        handler = make_interceptor_handler(router, fail_closed=False)
        gateway_request = {"arguments": {"prompt": "hi"}}
        out = handler({"mcp": {"gatewayRequest": gateway_request}})
        assert out["mcp"]["transformedGatewayRequest"] == gateway_request

    def test_handler_fails_closed_when_target_validation_rejects(self):
        target = _target("primary", "model-primary")
        router = DeterministicRouter([Rule(match=lambda r: True, targets=(target,))])
        handler = make_interceptor_handler(
            router,
            validate_target=lambda _target: (_ for _ in ()).throw(ValueError("stale")),
        )
        with pytest.raises(RoutePlanValidationError):
            handler({"mcp": {"gatewayRequest": {"arguments": {"prompt": "hi"}}}})

    def test_handler_authorizes_before_semantic_router_access(self):
        target = _target("primary", "model-primary")
        order: list[str] = []

        class Router:
            def route(self, _request):
                order.append("semantic-route")
                return RouteChain(targets=(target,))

        handler = make_interceptor_handler(
            Router(),
            authorize_route_selection=lambda _request: order.append("authorize-selection"),
        )
        handler({"mcp": {"gatewayRequest": {"arguments": {"prompt": "hi"}}}})

        assert order == ["authorize-selection", "semantic-route"]

    def test_request_from_event_reads_prompt_text(self):
        event = {"mcp": {"gatewayRequest": {"arguments": {"prompt": "please refund me"}}}}
        request = request_from_event(event)
        assert request.text == "please refund me"
        assert request.prompt_chars == len("please refund me")

    def test_apply_target_sets_model_on_params_when_no_arguments(self):
        # When the request uses 'params' (not 'arguments'), the model lands there.
        target = _target("t", "model-z", region="us-west-2")
        out = apply_target({"params": {"prompt": "hi"}}, target)
        assert out["params"]["model"] == "model-z"
        assert "arguments" not in out
        assert out["x-agentic-route"]["target"] == "t"
        assert out["x-agentic-route"]["region"] == "us-west-2"
        assert out["x-agentic-route"]["targetRef"] == target.ref


def test_route_provider_default_is_bedrock():
    # Sanity: the breaker key relies on provider.value; default provider is bedrock.
    assert _target("t", "m").provider is RouteProvider.BEDROCK
