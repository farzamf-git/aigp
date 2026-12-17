from __future__ import annotations

import pytest

from agentic_harness.control_plane.routing import (
    NoRouteError,
    RouteChain,
    RouteRequest,
    RouteTarget,
    RoutingEngine,
    RoutingGovernance,
)
from agentic_harness.shared.observability import (
    IdentityEvidence,
    JourneyContext,
    current_identity_evidence,
    identity_evidence_scope,
)


class _Router:
    def __init__(self, target: RouteTarget | None) -> None:
        self._target = target

    def route(self, _request):
        return RouteChain(targets=(self._target,)) if self._target is not None else None


def test_authorization_precedes_cache_and_emits_canonical_evidence() -> None:
    target = RouteTarget(name="haiku", model_id="model-haiku")
    order = []
    evidence = []
    governance = RoutingGovernance(
        authorize=lambda _request, _target: order.append("authorize"),
        cache_lookup=lambda _request, _target, _kwargs: order.append("cache") or {"cached": True},
    )
    result = RoutingEngine(
        _Router(target),
        governance=governance,
        evidence_sink=evidence.append,
    ).invoke(
        RouteRequest(
            journey=JourneyContext(journey_id="jrn-1"),
            identity_evidence=IdentityEvidence(authority_ref="authority-1"),
        ),
        lambda _target, _kwargs: pytest.fail("cache hit must avoid invocation"),
    )

    assert result.response == {"cached": True}
    assert order == ["authorize", "cache"]
    assert "routing.target.authorization.allowed" in {item.event for item in evidence}
    cache_evidence = next(item for item in evidence if item.event == "routing.target.cache_hit")
    assert cache_evidence.identity.target_ref == target.ref


def test_abstention_emits_evidence_without_invocation() -> None:
    evidence = []
    engine = RoutingEngine(_Router(None), evidence_sink=evidence.append)

    with pytest.raises(NoRouteError):
        engine.invoke(
            RouteRequest(journey_id="jrn-1"),
            lambda _target, _kwargs: pytest.fail("abstention must not invoke"),
        )

    assert evidence[-1].event == "routing.abstained"
    assert evidence[-1].outcome == "abstained"


def test_denied_target_authorization_never_reaches_cache() -> None:
    target = RouteTarget(name="haiku", model_id="model-haiku")
    evidence = []

    def deny(_request, _target):
        raise PermissionError("denied")

    governance = RoutingGovernance(
        authorize=deny,
        cache_lookup=lambda *_args: pytest.fail("cache must remain behind authorization"),
    )
    with pytest.raises(PermissionError):
        RoutingEngine(
            _Router(target),
            governance=governance,
            evidence_sink=evidence.append,
        ).invoke(
            RouteRequest(journey_id="jrn-1"),
            lambda *_args: pytest.fail("transport must remain behind authorization"),
        )

    assert "routing.target.authorization.denied" in {item.event for item in evidence}
    assert evidence[-1].event == "routing.target.terminal"


def test_request_without_override_inherits_ambient_identity_evidence() -> None:
    target = RouteTarget(name="haiku", model_id="model-haiku")
    seen = []
    ambient = IdentityEvidence(authority_ref="ambient-authority")

    with identity_evidence_scope(ambient):
        RoutingEngine(_Router(target)).invoke(
            RouteRequest(),
            lambda _target, _kwargs: seen.append(current_identity_evidence()) or {"ok": True},
        )

    assert seen == [ambient]
