"""The routing execution engine: select a chain, then invoke it resiliently.

``RoutingEngine.invoke(request, call)`` ties the pieces together:

1. **Route** — a :class:`Router` picks an ordered :class:`RouteChain` for the
   request (deterministic rules, semantic similarity, and/or complexity tier).
2. **Validate** — fail closed when the selected plan or its referenced target
   definitions are stale or incomplete.
3. **Per target, in chain order** — consult the optional health gate, then the
   circuit breaker, authorize the exact target, validate the request, check its
   identity-scoped cache, and invoke through the injected transport under a
   bounded retry policy. A blocked health gate or open breaker skips the target
   and fails over.
4. **Failover** — advance only for provider/transport failures. Identity, policy,
   contract, guardrail, registry, prompt, and validation failures are terminal.
   Exceptions listed in ``passthrough`` (e.g. a guardrail intervention) are
   first-class outcomes: they bypass retry/failover/degrade and propagate
   unchanged.
5. **Degrade** — if the chain is exhausted, apply the degradation policy to return
   a defined :class:`DegradedResponse`, else raise :class:`ChainExhaustedError`.

The actual model invocation is the injected ``call`` — ``(target, converse_kwargs)
-> response`` — so the engine stays transport-agnostic (the host wires it to
``agentic_harness.execution.inference``). Governance is injected through
:class:`RoutingGovernance`, preserving ownership in identity, policy, contracts,
registry, and caching. Prompt resolution is an injected ``resolve_prompt`` —
``(target) -> converse-kwargs-patch`` — so a failover to a different model family
carries the right prompt shape (via ``agentic_harness.shared.prompts``). Cache-hit telemetry is
extracted from each response's ``usage`` and emitted through
:class:`RoutingObservability` (spans + events + CloudWatch counters).

Everything is fail-open on telemetry; the resilience control flow is explicit.
"""

from __future__ import annotations

import asyncio
import time
from collections.abc import Callable
from time import perf_counter
from typing import Any, Protocol

from agentic_harness.control_plane.routing.errors import (
    ChainExhaustedError,
    NoRouteError,
    RoutePlanValidationError,
    TargetInvocationError,
)
from agentic_harness.control_plane.routing.governance.ports import RoutingGovernance
from agentic_harness.control_plane.routing.integrations.observability import (
    RoutingEvidenceSink,
    RoutingObservability,
)
from agentic_harness.control_plane.routing.plans.models import (
    CacheUsage,
    RouteOutcome,
    RouteRequest,
    RouteResult,
    RouteTarget,
)
from agentic_harness.control_plane.routing.resilience.circuit_breaker import CircuitBreaker
from agentic_harness.control_plane.routing.resilience.degradation import DegradationPolicy
from agentic_harness.control_plane.routing.resilience.failover import (
    FailoverPolicy,
    FailureDisposition,
)
from agentic_harness.control_plane.routing.resilience.retry import RetryPolicy
from agentic_harness.control_plane.routing.selection.routers import Router


class _HealthStatus(Protocol):
    value: str


class HealthGateDecision(Protocol):
    """Minimal health decision consumed without depending on agentic-health."""

    allowed: bool
    reason: str
    status: _HealthStatus


def _breaker_key(target: RouteTarget) -> str:
    """Circuit-breaker key: isolate by provider + region + model.

    Throttling on one region/model must not trip a healthy one, so the key is
    scoped narrowly rather than per-target-name.
    """
    return f"{target.provider.value}:{target.region}:{target.model_id}"


def extract_cache_usage(response: Any) -> CacheUsage:
    """Pull prompt-cache telemetry from a Converse-shaped response's ``usage``.

    Reads ``cacheReadInputTokens`` / ``cacheWriteInputTokens`` (0 when caching is
    unused) plus ``inputTokens`` (for the hit ratio). Never raises.
    """
    usage = {}
    if isinstance(response, dict):
        usage = response.get("usage") or {}
    try:
        return CacheUsage(
            read=int(usage.get("cacheReadInputTokens", 0) or 0),
            write=int(usage.get("cacheWriteInputTokens", 0) or 0),
            input_tokens=int(usage.get("inputTokens", 0) or 0),
        )
    except (TypeError, ValueError):
        return CacheUsage()


class RoutingEngine:
    """Route + failover + retry + circuit-break + degrade + cache-hit telemetry.

    Parameters
    ----------
    router:
        Chooses the :class:`RouteChain` for a request.
    retry_policy / circuit_breaker / degradation:
        The resilience layer (defaults: 3-attempt backoff, 5-failure breaker, no
        degradation).
    resolve_prompt:
        Optional ``(target) -> dict`` returning converse-kwargs to merge for that
        target (e.g. the target-family prompt via ``agentic_harness.shared.prompts``). Absent =>
        the caller's kwargs are used unchanged.
    observability:
        Optional ``agentic_harness.shared.observability`` instrumentation; defaults to a scoped
        one so routed calls are traced + cache hits reach CloudWatch out of the box.
    """

    def __init__(
        self,
        router: Router,
        *,
        retry_policy: RetryPolicy | None = None,
        circuit_breaker: CircuitBreaker | None = None,
        degradation: DegradationPolicy | None = None,
        resolve_prompt: Callable[[RouteTarget], dict] | None = None,
        passthrough: tuple[type[Exception], ...] = (),
        observability: Any | None = None,
        governance: RoutingGovernance | None = None,
        failover_policy: FailoverPolicy | None = None,
        health_gate: Callable[[RouteTarget], HealthGateDecision] | None = None,
        health_feedback: Callable[[RouteTarget, bool, str], None] | None = None,
        evidence_sink: RoutingEvidenceSink | None = None,
        sleeper: Callable[[float], None] = time.sleep,
    ) -> None:
        self._router = router
        self._retry = retry_policy or RetryPolicy()
        self._breaker = circuit_breaker or CircuitBreaker()
        self._degradation = degradation or DegradationPolicy()
        self._resolve_prompt = resolve_prompt
        # Exceptions that are first-class *outcomes*, not provider failures — they
        # bypass retry/failover/degradation and propagate unchanged (e.g. a
        # guardrail intervention, which the caller maps to human review).
        self._passthrough = passthrough
        self._governance = governance or RoutingGovernance()
        self._failover = failover_policy or FailoverPolicy()
        self._health_gate = health_gate
        self._health_feedback = health_feedback
        self._sleeper = sleeper
        self._obs = (
            observability
            if isinstance(observability, RoutingObservability)
            else RoutingObservability(observability, evidence_sink=evidence_sink)
        )
        if isinstance(observability, RoutingObservability) and evidence_sink is not None:
            self._obs.bind_evidence_sink(evidence_sink)

    def invoke(
        self,
        request: RouteRequest,
        call: Callable[[RouteTarget, dict], Any],
        *,
        converse_kwargs: dict | None = None,
    ) -> RouteResult:
        """Route ``request`` and invoke the chosen target chain resiliently.

        ``call(target, kwargs) -> response`` performs the actual model invocation
        for a target. ``converse_kwargs`` is the base Converse payload; per target
        the resolved prompt patch is merged in. Returns a :class:`RouteResult`
        (ok / failed_over / degraded); raises :class:`ChainExhaustedError` only
        when the chain is exhausted and no degradation fallback applies.
        """
        with self._obs.request_scope(request):
            return self._invoke_scoped(
                request,
                call,
                converse_kwargs=converse_kwargs,
            )

    async def invoke_async(
        self,
        request: RouteRequest,
        call: Callable[[RouteTarget, dict], Any],
        *,
        converse_kwargs: dict | None = None,
    ) -> RouteResult:
        """Run the synchronous transport engine without blocking the event loop.

        The routing state machine and existing Gateway transports are synchronous.
        ``asyncio.to_thread`` preserves context variables while isolating retry
        backoff and network I/O from an async AgentCore runtime worker.
        """

        return await asyncio.to_thread(
            self.invoke,
            request,
            call,
            converse_kwargs=converse_kwargs,
        )

    def _invoke_scoped(
        self,
        request: RouteRequest,
        call: Callable[[RouteTarget, dict], Any],
        *,
        converse_kwargs: dict | None = None,
    ) -> RouteResult:
        """Run routing with journey and identity evidence scopes already bound."""

        # Semantic selection can consult an embedding cache and vector backend.
        # Authorize that operation before either cache or provider access;
        # selected-target authorization still runs before every target attempt.
        try:
            self._governance.authorize_route_selection(request)
        except Exception:
            self._obs.evidence(
                "routing.selection.authorization.denied",
                request,
                outcome="denied",
                decision_effect="deny",
            )
            raise
        self._obs.evidence(
            "routing.selection.authorization.allowed",
            request,
            outcome="allowed",
            decision_effect="allow",
        )
        chain = self._router.route(request)
        if not chain:
            self._obs.evidence(
                "routing.abstained",
                request,
                outcome="abstained",
                attributes={"routing.reason": "no-route"},
            )
            raise NoRouteError("no router produced a target chain for the request")
        authorized_targets = self._governance.filter_candidates(request, chain.targets)
        if not authorized_targets:
            self._obs.evidence(
                "routing.abstained",
                request,
                outcome="denied",
                decision_effect="deny",
                attributes={"routing.reason": "no-authorized-target"},
            )
            raise NoRouteError("identity policy removed every route candidate")
        if authorized_targets != chain.targets:
            chain = chain.model_copy(update={"targets": authorized_targets})
        base_kwargs = dict(converse_kwargs or {})
        attempts = 0
        last_error: Exception | None = None
        outcome = RouteOutcome.OK

        with self._obs.span(
            "routing.invoke",
            agent=request.agent or "",
            task=request.task or "",
            plan_id=chain.plan_id,
            plan_version=chain.plan_version,
        ):
            self._governance.validate_chain(chain)
            self._obs.evidence(
                "routing.choice.selected",
                request,
                target=chain.targets[0],
                outcome="selected",
                attributes={
                    "routing.plan.id": chain.plan_id,
                    "routing.plan.version": chain.plan_version,
                    "routing.target.count": len(chain.targets),
                },
            )
            self._obs.event(
                "routing_plan_selected",
                plan_id=chain.plan_id,
                plan_version=chain.plan_version,
                target_count=len(chain.targets),
            )
            for index, target in enumerate(chain.targets):
                key = _breaker_key(target)
                if self._health_gate is not None:
                    decision = self._health_gate(target)
                    if not decision.allowed:
                        attempts += 1
                        last_error = TargetInvocationError(
                            target.name,
                            RuntimeError(decision.reason),
                        )
                        self._breaker.record_neutral(key)
                        self._obs.event(
                            "routing_target_health_blocked",
                            target=target.name,
                            target_ref=target.ref,
                            health_status=decision.status.value,
                            reason=decision.reason,
                            plan_id=chain.plan_id,
                        )
                        self._obs.record_target_attempt(
                            target,
                            outcome="health_blocked",
                            latency_ms=0,
                        )
                        self._obs.evidence(
                            "routing.failover.advanced",
                            request,
                            target=target,
                            outcome="health_blocked",
                            attributes={
                                "routing.has_next": index < len(chain.targets) - 1,
                            },
                        )
                        outcome = RouteOutcome.FAILED_OVER
                        continue
                if not self._breaker.allow(key):
                    self._obs.event(
                        "routing_circuit_open",
                        target=target.name,
                        target_ref=target.ref,
                        key=key,
                        plan_id=chain.plan_id,
                    )
                    self._obs.record_target_attempt(target, outcome="circuit_open", latency_ms=0)
                    self._obs.evidence(
                        "routing.failover.advanced",
                        request,
                        target=target,
                        outcome="circuit_open",
                        attributes={"routing.has_next": index < len(chain.targets) - 1},
                    )
                    outcome = RouteOutcome.FAILED_OVER
                    continue

                target_kwargs = dict(base_kwargs)
                if self._resolve_prompt is not None:
                    try:
                        patch = self._resolve_prompt(target)
                        if patch:
                            if "modelId" in patch:
                                raise RoutePlanValidationError(
                                    "prompt resolution cannot override the selected target model"
                                )
                            target_kwargs.update(patch)
                    except RoutePlanValidationError:
                        self._obs.event(
                            "routing_prompt_resolve_failed",
                            target=target.name,
                            prompt_ref=target.prompt_ref or "",
                            error="RoutePlanValidationError",
                        )
                        raise
                    except Exception as exc:
                        self._obs.event(
                            "routing_prompt_resolve_failed",
                            target=target.name,
                            prompt_ref=target.prompt_ref or "",
                            error=type(exc).__name__,
                        )
                        raise RoutePlanValidationError(
                            f"prompt resolution failed for target {target.name!r}"
                        ) from exc
                # The selected target is authoritative. Assign it after the
                # prompt patch so cache material, authorization, validation,
                # telemetry, and transport cannot diverge on model identity.
                target_kwargs["modelId"] = target.model_id

                started = perf_counter()
                try:
                    with self._obs.span(
                        "routing.target",
                        target=target.name,
                        target_ref=target.ref,
                        provider=target.provider.value,
                        region=target.region,
                        plan_id=chain.plan_id,
                        contract_ref=target.contract_ref or "",
                        gateway_target_ref=target.gateway_target_ref or "",
                    ):
                        response, cache_hit = self._invoke_target(
                            request,
                            target,
                            target_kwargs,
                            call,
                        )
                except self._passthrough:
                    # First-class outcome (e.g. guardrail intervention): do not
                    # retry, fail over, or degrade — propagate unchanged.
                    self._breaker.record_neutral(key)
                    raise
                except Exception as exc:  # noqa: BLE001 - classify + fail over/terminal
                    latency_ms = max((perf_counter() - started) * 1_000, 0)
                    disposition = self._failover.classify(exc)
                    if disposition is FailureDisposition.TERMINAL:
                        self._breaker.record_neutral(key)
                        self._obs.record_target_attempt(
                            target,
                            outcome="terminal",
                            latency_ms=latency_ms,
                        )
                        self._obs.event(
                            "routing_target_terminal",
                            target=target.name,
                            target_ref=target.ref,
                            contract_ref=target.contract_ref or "",
                            error=type(exc).__name__,
                            plan_id=chain.plan_id,
                        )
                        self._obs.evidence(
                            "routing.target.terminal",
                            request,
                            target=target,
                            outcome="terminal",
                            attributes={"error.type": type(exc).__name__},
                        )
                        raise
                    attempts += 1
                    normalized = (
                        exc
                        if isinstance(exc, TargetInvocationError)
                        else TargetInvocationError(target.name, exc)
                    )
                    last_error = normalized
                    self._breaker.record_failure(key)
                    self._obs.record_target_attempt(
                        target,
                        outcome="failed",
                        latency_ms=latency_ms,
                    )
                    self._obs.event(
                        "routing_target_failed",
                        target=target.name,
                        target_ref=target.ref,
                        model=target.model_id,
                        error=type(exc).__name__,
                        circuit_state=self._breaker.state(key).value,
                        plan_id=chain.plan_id,
                        will_failover=index < len(chain.targets) - 1,
                    )
                    self._obs.evidence(
                        "routing.failover.advanced",
                        request,
                        target=target,
                        outcome="failed_over",
                        attributes={
                            "error.type": type(exc).__name__,
                            "routing.has_next": index < len(chain.targets) - 1,
                        },
                    )
                    self._record_health(target, False, type(exc).__name__)
                    outcome = RouteOutcome.FAILED_OVER
                    continue

                attempts += 1
                self._breaker.record_success(key)
                latency_ms = max((perf_counter() - started) * 1_000, 0)
                cache = extract_cache_usage(response)
                self._obs.record_cache_usage(cache, target)
                self._obs.record_target_attempt(
                    target,
                    outcome="cache_hit" if cache_hit else "ok",
                    latency_ms=latency_ms,
                )
                self._obs.event(
                    "routing_target_ok",
                    target=target.name,
                    target_ref=target.ref,
                    model=target.model_id,
                    attempt=attempts,
                    plan_id=chain.plan_id,
                    plan_version=chain.plan_version,
                    contract_ref=target.contract_ref or "",
                    gateway_target_ref=target.gateway_target_ref or "",
                    cache_hit=cache_hit,
                    failed_over=index > 0,
                )
                self._obs.evidence(
                    "routing.target.completed",
                    request,
                    target=target,
                    outcome="cache_hit" if cache_hit else "ok",
                    attributes={
                        "routing.failed_over": index > 0,
                        "routing.attempt": attempts,
                    },
                )
                self._record_health(target, True, "OK")
                return RouteResult(
                    target=target,
                    outcome=RouteOutcome.OK if index == 0 else RouteOutcome.FAILED_OVER,
                    response=response,
                    attempts=attempts,
                    cache=cache,
                    plan_id=chain.plan_id,
                    plan_version=chain.plan_version,
                )

            # Chain exhausted — try graceful degradation.
            degraded = self._degradation.degrade(request, last_error)
            if degraded is not None:
                self._obs.event("routing_degraded", reason=degraded.reason, attempts=attempts)
                self._obs.evidence(
                    "routing.degraded",
                    request,
                    outcome="degraded",
                    attributes={"routing.attempts": attempts},
                )
                return RouteResult(
                    target=chain.targets[-1] if chain.targets else None,
                    outcome=RouteOutcome.DEGRADED,
                    response=degraded,
                    attempts=attempts,
                    reason=degraded.reason,
                    plan_id=chain.plan_id,
                    plan_version=chain.plan_version,
                )
            self._obs.event("routing_exhausted", attempts=attempts)
            self._obs.evidence(
                "routing.exhausted",
                request,
                outcome="exhausted",
                attributes={"routing.attempts": attempts},
            )
            _ = outcome  # explicit: exhausted after failovers
            raise ChainExhaustedError(attempts, last_error)

    def _record_health(self, target: RouteTarget, healthy: bool, reason: str) -> None:
        if self._health_feedback is None:
            return
        try:
            self._health_feedback(target, healthy, reason)
        except Exception:
            return

    def _invoke_target(
        self,
        request: RouteRequest,
        target: RouteTarget,
        kwargs: dict,
        call: Callable[[RouteTarget, dict], Any],
    ) -> tuple[Any, bool]:
        """Authorize, validate, cache, and invoke one selected target."""
        attempt = 0
        while True:
            attempt += 1
            try:
                # Authorization precedes cache access so a hit can never bypass
                # target-specific identity or policy enforcement.
                try:
                    self._governance.authorize(request, target)
                except Exception:
                    self._obs.evidence(
                        "routing.target.authorization.denied",
                        request,
                        target=target,
                        outcome="denied",
                        decision_effect="deny",
                    )
                    raise
                self._obs.evidence(
                    "routing.target.authorization.allowed",
                    request,
                    target=target,
                    outcome="allowed",
                    decision_effect="allow",
                )
                self._governance.validate_request(request, target, kwargs)
                if attempt == 1:
                    cached = self._governance.cache_lookup(request, target, kwargs)
                    if cached is not None:
                        self._governance.validate_response(request, target, cached)
                        self._obs.event(
                            "routing_target_cache_hit",
                            target=target.name,
                            target_ref=target.ref,
                        )
                        self._obs.evidence(
                            "routing.target.cache_hit",
                            request,
                            target=target,
                            outcome="cache_hit",
                        )
                        return cached, True

                response = call(target, kwargs)
                self._governance.validate_response(request, target, response)
                self._governance.cache_store(request, target, kwargs, response)
                return response, False
            except Exception as exc:  # noqa: BLE001 - retry-or-raise per policy
                if not self._retry.should_retry(exc, attempt):
                    raise
                delay = self._retry.backoff_for(exc, attempt)
                self._obs.event(
                    "routing_retry",
                    target=target.name,
                    attempt=attempt,
                    delay_s=round(delay, 3),
                    error=type(exc).__name__,
                )
                if delay > 0:
                    self._sleeper(delay)
