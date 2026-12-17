import pytest

from agentic_harness.control_plane.routing import (
    DeterministicRouter,
    RouteRequest,
    RouteTarget,
    RoutingEngine,
    RoutingGovernance,
    Rule,
)
from agentic_harness.control_plane.routing.errors import NoRouteError
from agentic_harness.shared.observability import IdentityEvidence


def test_identity_filter_runs_before_target_attempts():
    target = RouteTarget(name="restricted", model_id="model")
    engine = RoutingEngine(
        DeterministicRouter([Rule(match=lambda _request: True, targets=(target,))]),
        governance=RoutingGovernance(
            filter_candidates=lambda request, targets: (
                targets if request.identity_evidence.actor_binding_ref == "allowed" else ()
            )
        ),
    )
    with pytest.raises(NoRouteError, match="identity policy"):
        engine.invoke(
            RouteRequest(
                identity_evidence=IdentityEvidence(actor_binding_ref="wrong"),
            ),
            lambda *_args: {},
        )
