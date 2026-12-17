"""Routing selection: deterministic, semantic, complexity, and combinators.

Every router produces a :class:`RouteChain` (an ordered target list) so the
downstream resilience layer treats them identically. Three routing strategies:

- :class:`DeterministicRouter` — a first-match rule table over a request's
  structured attributes (agent/task/tenant/prompt size/tags). Fast, predictable,
  offline, zero model calls. The default plane. :meth:`DeterministicRouter.route_explained`
  additionally reports which rule (or the default) decided the route.
- :class:`SemanticRouter` — routes by *meaning*: embed the request text and match
  it against labeled route exemplars (nearest-centroid over cosine similarity).
  Embeddings come from an injected ``embed`` callable (the host wires Bedrock
  Titan embeddings via ``agentic_harness.execution.inference``), so this module stays offline/
  testable and never hard-codes a provider. We own the exemplars and threshold —
  deliberately NOT Bedrock's native prompt router (single-family, opaque).
- :class:`PersistentSemanticRouter` — the governed semantic plane backed by an
  injected persistent vector store and a versioned :class:`ExemplarSet`; store
  results carry only approved target references (resolved against the active
  plan, fail-closed) and it supports ``off``/``shadow``/``serve`` modes.
- :class:`ComplexityRouter` — routes by *difficulty*: it consumes a
  ``ComplexityCalculator`` (from :mod:`agentic_harness.control_plane.routing.complexity`) and maps the
  assessed tier to a governed target chain, also with ``off``/``shadow``/``serve``
  modes. Assessment lives in ``complexity.py``; this router only selects.

Two combinators compose the strategies above:

- :class:`CompositeRouter` — try routers in order; the first non-``None`` chain
  wins (e.g. deterministic first, semantic as fallback, a deterministic default
  last).
- :class:`IntersectingRouter` — require every router to agree on a target, so
  two planes (e.g. semantic meaning and complexity suitability) jointly constrain
  the route and abstain on conflict.

A router returns ``None`` when it has no opinion, so a composite can defer.
"""

from __future__ import annotations

import math
from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass, field
from threading import Lock
from typing import Protocol

from agentic_harness.control_plane.routing.errors import (
    RoutePlanValidationError,
    SemanticRoutingUnavailable,
)
from agentic_harness.control_plane.routing.plans.models import (
    ComplexityAssessment,
    ComplexityRouteDecision,
    DeterministicRouteDecision,
    ExemplarSet,
    RouteChain,
    RouteRequest,
    RouteTarget,
    SemanticRouteDecision,
    SemanticRouteMatch,
    SemanticRoutingMode,
)


class Router(Protocol):
    """Maps a request to an ordered target chain, or ``None`` (no opinion)."""

    def route(self, request: RouteRequest) -> RouteChain | None: ...


@dataclass(frozen=True)
class Rule:
    """One deterministic rule: a predicate over a request -> a target chain.

    ``match`` returns True when the rule applies; ``targets`` is the chain to use.
    Rules are evaluated in order; the first match wins.
    """

    match: Callable[[RouteRequest], bool]
    targets: tuple[RouteTarget, ...]
    name: str = ""
    rule_id: str | None = None


@dataclass(frozen=True)
class DeterministicRouteSelection:
    """Operational route selection plus separately bounded decision evidence."""

    chain: RouteChain
    decision: DeterministicRouteDecision
    matched_index: int | None = None
    matched_rule: str | None = None

    @property
    def used_default(self) -> bool:
        return self.decision.used_default


class DeterministicRouter:
    """First-match rule table over request attributes. No model calls."""

    def __init__(
        self,
        rules: Sequence[Rule],
        *,
        default: Sequence[RouteTarget] = (),
        plan_id: str = "default",
        plan_version: str = "v1",
        decision_hook: Callable[[DeterministicRouteDecision], None] | None = None,
    ) -> None:
        self._rules = list(rules)
        self._default = tuple(default)
        self._plan_id = plan_id
        self._plan_version = plan_version
        self._decision_hook = decision_hook

    def route(self, request: RouteRequest) -> RouteChain | None:
        """Return the selected :class:`RouteChain`, or ``None`` (no route)."""

        decision = self.route_explained(request)
        return decision.chain if decision is not None else None

    def route_explained(self, request: RouteRequest) -> DeterministicRouteSelection | None:
        """Route ``request`` and report which rule (or the default) decided it.

        Same first-match semantics as :meth:`route`; additionally surfaces the
        matched rule's name and table index so callers can explain the decision
        without re-implementing the matching loop. Returns ``None`` only when no
        rule matches and no default is configured.
        """

        for index, rule in enumerate(self._rules):
            rule_id = rule.rule_id or (
                rule.name
                if rule.name
                and len(rule.name) <= 96
                and all(char.isalnum() or char in "_.:/-" for char in rule.name)
                else f"rule-{index}"
            )
            try:
                matched = rule.match(request)
            except Exception as exc:
                self._emit(
                    DeterministicRouteDecision(
                        reason="rule-evaluation-error",
                        selected=False,
                        rule_id=rule_id,
                        plan_id=self._plan_id,
                        plan_version=self._plan_version,
                    )
                )
                raise RoutePlanValidationError(
                    f"deterministic rule at index {index} failed evaluation"
                ) from exc
            if matched:
                chain = RouteChain(
                    targets=rule.targets,
                    plan_id=self._plan_id,
                    plan_version=self._plan_version,
                )
                decision = DeterministicRouteDecision(
                    reason="rule-match",
                    selected=True,
                    used_default=False,
                    rule_id=rule_id,
                    plan_id=self._plan_id,
                    plan_version=self._plan_version,
                    target_refs=tuple(target.ref for target in chain.targets),
                )
                self._emit(decision)
                return DeterministicRouteSelection(
                    chain=chain,
                    decision=decision,
                    matched_index=index,
                    matched_rule=rule.name or None,
                )
        if self._default:
            chain = RouteChain(
                targets=self._default,
                plan_id=self._plan_id,
                plan_version=self._plan_version,
            )
            decision = DeterministicRouteDecision(
                reason="default-match",
                selected=True,
                used_default=True,
                plan_id=self._plan_id,
                plan_version=self._plan_version,
                target_refs=tuple(target.ref for target in chain.targets),
            )
            self._emit(decision)
            return DeterministicRouteSelection(
                chain=chain,
                decision=decision,
                matched_index=None,
            )
        self._emit(
            DeterministicRouteDecision(
                reason="no-route",
                selected=False,
                plan_id=self._plan_id,
                plan_version=self._plan_version,
            )
        )
        return None

    def _emit(self, decision: DeterministicRouteDecision) -> None:
        if self._decision_hook is None:
            return
        try:
            self._decision_hook(decision)
        except Exception:
            return


@dataclass
class RouteExemplar:
    """A labeled example that maps to a target chain, with a precomputed vector."""

    text: str
    targets: tuple[RouteTarget, ...]
    vector: list[float] = field(default_factory=list)


def _cosine(a: Sequence[float], b: Sequence[float]) -> float:
    if not a or not b or len(a) != len(b):
        return 0.0
    dot = sum(x * y for x, y in zip(a, b, strict=False))
    na = math.sqrt(sum(x * x for x in a))
    nb = math.sqrt(sum(y * y for y in b))
    return (dot / (na * nb)) if na and nb else 0.0


class SemanticRouter:
    """Route by meaning via nearest-exemplar cosine similarity over embeddings.

    ``embed`` is an injected ``(text) -> vector`` callable (host wires Bedrock
    Titan embeddings). Exemplars are embedded lazily on first use (cached). A
    request routes to the exemplar's chain when the best similarity meets
    ``threshold``; below it, the router returns ``None`` (no confident opinion —
    a composite falls back to deterministic/default).
    """

    def __init__(
        self,
        exemplars: Sequence[RouteExemplar],
        embed: Callable[[str], list[float]],
        *,
        threshold: float = 0.6,
    ) -> None:
        self._exemplars = list(exemplars)
        self._embed = embed
        self._threshold = threshold
        self._embedded = False
        self._embedding_lock = Lock()

    def _ensure_embedded(self) -> None:
        if self._embedded:
            return
        with self._embedding_lock:
            if self._embedded:
                return
            for ex in self._exemplars:
                if not ex.vector:
                    ex.vector = self._embed(ex.text)
            self._embedded = True

    def route(self, request: RouteRequest) -> RouteChain | None:
        text = request.text
        if not text or not self._exemplars:
            return None
        self._ensure_embedded()
        query = self._embed(text)
        best: RouteExemplar | None = None
        best_score = -1.0
        for ex in self._exemplars:
            score = _cosine(query, ex.vector)
            if score > best_score:
                best_score, best = score, ex
        if best is not None and best_score >= self._threshold:
            return RouteChain(targets=best.targets)
        return None


class SemanticRouteStore(Protocol):
    """Persistent nearest-exemplar lookup supplied by the host composition."""

    def lookup(
        self,
        exemplar_set: ExemplarSet,
        embedding: tuple[float, ...],
        *,
        threshold: float,
        top_k: int,
    ) -> SemanticRouteMatch | None: ...


class PersistentSemanticRouter:
    """Governed semantic router backed by an injected persistent vector store.

    The canonical exemplar manifest and target definitions remain routing-owned.
    The store is only a rebuildable vector projection. Any returned target
    reference is resolved against the active typed route plan before it can
    become a :class:`RouteChain`.
    """

    def __init__(
        self,
        exemplar_set: ExemplarSet,
        targets: Sequence[RouteTarget],
        *,
        embed: Callable[[str], Sequence[float]],
        store: SemanticRouteStore,
        mode: SemanticRoutingMode | str = SemanticRoutingMode.SHADOW,
        threshold: float = 0.75,
        top_k: int = 1,
        decision_hook: Callable[[SemanticRouteDecision], None] | None = None,
    ) -> None:
        if not 0 <= threshold <= 1:
            raise ValueError("semantic routing threshold must be between 0 and 1")
        if not 1 <= top_k <= 100:
            raise ValueError("semantic routing top_k must be between 1 and 100")
        target_map = {target.ref: target for target in targets}
        if len(target_map) != len(tuple(targets)):
            raise ValueError("semantic routing target references must be unique")
        self._set = exemplar_set
        self._targets: Mapping[str, RouteTarget] = target_map
        self._embed = embed
        self._store = store
        self._mode = SemanticRoutingMode(mode)
        self._threshold = threshold
        self._top_k = top_k
        self._decision_hook = decision_hook

    def route(self, request: RouteRequest) -> RouteChain | None:
        if self._mode is SemanticRoutingMode.OFF:
            self._emit(SemanticRouteDecision(mode=self._mode, reason="disabled"))
            return None
        if not request.text or not request.text.strip():
            self._emit(SemanticRouteDecision(mode=self._mode, reason="no-text"))
            return None
        try:
            embedding = tuple(float(value) for value in self._embed(request.text))
            if len(embedding) != self._set.dimensions:
                raise SemanticRoutingUnavailable("embedding dimensions do not match exemplar set")
            match = self._store.lookup(
                self._set,
                embedding,
                threshold=self._threshold,
                top_k=self._top_k,
            )
        except SemanticRoutingUnavailable:
            self._emit(
                SemanticRouteDecision(
                    mode=self._mode,
                    reason="semantic-plane-unavailable",
                    exemplar_set_ref=self._set.ref,
                )
            )
            return None

        if match is None or match.similarity < self._threshold:
            self._emit(
                SemanticRouteDecision(
                    mode=self._mode,
                    reason="below-threshold" if match is not None else "no-match",
                    exemplar_id=match.exemplar_id if match else None,
                    exemplar_set_ref=self._set.ref,
                    similarity=match.similarity if match else None,
                )
            )
            return None
        if match.exemplar_set_ref != self._set.ref:
            raise RoutePlanValidationError("semantic match references a stale exemplar set")
        missing = [ref for ref in match.target_refs if ref not in self._targets]
        if missing:
            raise RoutePlanValidationError(
                "semantic match references targets outside the active route plan: "
                + ", ".join(sorted(missing))
            )

        targets = tuple(self._targets[ref] for ref in match.target_refs)
        selected = self._mode is SemanticRoutingMode.SERVE
        self._emit(
            SemanticRouteDecision(
                mode=self._mode,
                reason="selected" if selected else "shadow-match",
                selected=selected,
                exemplar_id=match.exemplar_id,
                exemplar_set_ref=self._set.ref,
                similarity=match.similarity,
                target_refs=match.target_refs,
            )
        )
        if not selected:
            return None
        return RouteChain(
            targets=targets,
            plan_id=self._set.plan_id,
            plan_version=self._set.plan_version,
        )

    def _emit(self, decision: SemanticRouteDecision) -> None:
        if self._decision_hook is None:
            return
        try:
            self._decision_hook(decision)
        except Exception:
            return


class CompositeRouter:
    """Try each router in order; return the first non-``None`` chain.

    Typical order: ``[DeterministicRouter, SemanticRouter]`` — rules win when they
    match, semantic handles the rest, and a final default (on the deterministic
    router) guarantees a chain.
    """

    def __init__(self, routers: Sequence[Router]) -> None:
        self._routers = list(routers)

    def route(self, request: RouteRequest) -> RouteChain | None:
        for router in self._routers:
            chain = router.route(request)
            if chain:
                return chain
        return None


class IntersectingRouter:
    """Require every router to agree on at least one target.

    Target order follows the first router. This lets semantic meaning and
    complexity suitability jointly constrain a route without either plane
    selecting an unauthorized target.
    """

    def __init__(self, routers: Sequence[Router]) -> None:
        if len(routers) < 2:
            raise ValueError("intersecting routing requires at least two routers")
        self._routers = tuple(routers)

    def route(self, request: RouteRequest) -> RouteChain | None:
        chains: list[RouteChain] = []
        for router in self._routers:
            chain = router.route(request)
            if not chain:
                return None
            chains.append(chain)
        allowed = {target.ref for target in chains[0].targets}
        for chain in chains[1:]:
            allowed &= {target.ref for target in chain.targets}
        targets = tuple(target for target in chains[0].targets if target.ref in allowed)
        if not targets:
            return None
        return RouteChain(
            targets=targets,
            plan_id=chains[0].plan_id,
            plan_version=chains[0].plan_version,
        )


class ComplexityCalculator(Protocol):
    """Produce versioned, explainable complexity evidence."""

    def __call__(self, request: RouteRequest) -> ComplexityAssessment: ...


class ComplexityRouter:
    """Map deterministic-first complexity evidence to a governed target chain."""

    def __init__(
        self,
        calculator: ComplexityCalculator,
        tier_targets: Mapping[object, Sequence[str]],
        targets: Sequence[RouteTarget],
        *,
        mode: SemanticRoutingMode | str = SemanticRoutingMode.SHADOW,
        threshold: float = 0.0,
        plan_id: str = "default",
        plan_version: str = "v1",
        decision_hook: Callable[[ComplexityRouteDecision], None] | None = None,
    ) -> None:
        if not 0 <= threshold <= 1:
            raise ValueError("complexity routing threshold must be between 0 and 1")
        target_map = {target.ref: target for target in targets}
        if len(target_map) != len(tuple(targets)):
            raise ValueError("complexity routing target references must be unique")
        # Normalize + validate the tier -> target-ref mapping up front so a
        # misconfigured plan fails at construction, not mid-route. Every
        # referenced target must exist in the active plan (fail closed).
        from agentic_harness.control_plane.routing.plans.models import ComplexityTier

        normalized: dict[ComplexityTier, tuple[str, ...]] = {}
        for tier, refs in tier_targets.items():
            tier_key = ComplexityTier(tier)
            refs_tuple = tuple(refs)
            if not refs_tuple:
                raise ValueError(f"complexity tier {tier_key.value!r} maps to no targets")
            missing = [ref for ref in refs_tuple if ref not in target_map]
            if missing:
                raise RoutePlanValidationError(
                    "complexity tier "
                    f"{tier_key.value!r} references targets outside the active route "
                    "plan: " + ", ".join(sorted(missing))
                )
            unsupported = [
                ref
                for ref in refs_tuple
                if target_map[ref].complexity_tiers
                and tier_key.value not in target_map[ref].complexity_tiers
            ]
            if unsupported:
                raise RoutePlanValidationError(
                    f"complexity tier {tier_key.value!r} references targets that do not "
                    "declare support: " + ", ".join(sorted(unsupported))
                )
            normalized[tier_key] = refs_tuple
        if not normalized:
            raise ValueError("complexity routing requires at least one tier mapping")
        self._calculator = calculator
        self._targets: Mapping[str, RouteTarget] = target_map
        self._tier_targets = normalized
        self._mode = SemanticRoutingMode(mode)
        self._threshold = threshold
        self._plan_id = plan_id
        self._plan_version = plan_version
        self._decision_hook = decision_hook

    def route(self, request: RouteRequest) -> RouteChain | None:
        if self._mode is SemanticRoutingMode.OFF:
            self._emit(ComplexityRouteDecision(mode=self._mode, reason="disabled"))
            return None

        try:
            assessment = self._calculator(request)
        except Exception:  # noqa: BLE001 - assessment failure must not break routing
            self._emit(ComplexityRouteDecision(mode=self._mode, reason="calculator-unavailable"))
            return None

        if assessment.confidence < self._threshold:
            self._emit(
                ComplexityRouteDecision(
                    mode=self._mode,
                    reason="below-threshold",
                    tier=assessment.tier,
                    score=assessment.score,
                    confidence=assessment.confidence,
                    calculator_version=assessment.calculator_version,
                    feature_policy_version=assessment.feature_policy_version,
                    source=assessment.source,
                    feature_tier=assessment.feature_tier,
                    feature_score=assessment.feature_score,
                    content_tier=assessment.content_tier,
                    content_score=assessment.content_score,
                    content_confidence=assessment.content_confidence,
                    reason_codes=assessment.reason_codes,
                    content_reason_codes=assessment.content_reason_codes,
                    content_analyzer_version=assessment.content_analyzer_version,
                )
            )
            return None

        refs = self._tier_targets.get(assessment.tier)
        if not refs:
            self._emit(
                ComplexityRouteDecision(
                    mode=self._mode,
                    reason="tier-unmapped",
                    tier=assessment.tier,
                    score=assessment.score,
                    confidence=assessment.confidence,
                    calculator_version=assessment.calculator_version,
                    feature_policy_version=assessment.feature_policy_version,
                    source=assessment.source,
                    feature_tier=assessment.feature_tier,
                    feature_score=assessment.feature_score,
                    content_tier=assessment.content_tier,
                    content_score=assessment.content_score,
                    content_confidence=assessment.content_confidence,
                    reason_codes=assessment.reason_codes,
                    content_reason_codes=assessment.content_reason_codes,
                    content_analyzer_version=assessment.content_analyzer_version,
                )
            )
            return None

        # Defense in depth: refs were validated at construction, but resolve
        # again so a mutated mapping can never route to an unapproved target.
        missing = [ref for ref in refs if ref not in self._targets]
        if missing:
            raise RoutePlanValidationError(
                "complexity match references targets outside the active route plan: "
                + ", ".join(sorted(missing))
            )
        targets = tuple(self._targets[ref] for ref in refs)
        selected = self._mode is SemanticRoutingMode.SERVE
        self._emit(
            ComplexityRouteDecision(
                mode=self._mode,
                reason="selected" if selected else "shadow-match",
                selected=selected,
                tier=assessment.tier,
                score=assessment.score,
                confidence=assessment.confidence,
                calculator_version=assessment.calculator_version,
                feature_policy_version=assessment.feature_policy_version,
                source=assessment.source,
                target_refs=refs,
                feature_tier=assessment.feature_tier,
                feature_score=assessment.feature_score,
                content_tier=assessment.content_tier,
                content_score=assessment.content_score,
                content_confidence=assessment.content_confidence,
                reason_codes=assessment.reason_codes,
                content_reason_codes=assessment.content_reason_codes,
                content_analyzer_version=assessment.content_analyzer_version,
            )
        )
        if not selected:
            return None
        return RouteChain(
            targets=targets,
            plan_id=self._plan_id,
            plan_version=self._plan_version,
        )

    def _emit(self, decision: ComplexityRouteDecision) -> None:
        if self._decision_hook is None:
            return
        try:
            self._decision_hook(decision)
        except Exception:  # noqa: BLE001 - decision evidence is best-effort
            return
