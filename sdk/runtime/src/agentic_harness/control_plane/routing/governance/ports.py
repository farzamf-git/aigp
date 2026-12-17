"""Injected governance ports for selection and selected-target execution.

Routing owns selection and resilience. Other AIGP capabilities keep ownership of
their concerns and are composed here through narrow hooks:

- Registry validates that named target records exist and are current.
- Contracts validate request/response shapes and target bindings.
- Identity/policies authorize each attempt.
- Cache performs an identity-authorized, selected-target lookup/write.

The hooks use plain callables so this package does not absorb those modules or
their deployment/runtime clients.
"""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass
from typing import Any

from agentic_harness.control_plane.routing.plans.models import RouteChain, RouteRequest, RouteTarget


def _validate_chain(_chain: RouteChain) -> None:
    return None


def _filter_candidates(
    _request: RouteRequest,
    targets: tuple[RouteTarget, ...],
) -> tuple[RouteTarget, ...]:
    return targets


def _authorize_route_selection(_request: RouteRequest) -> None:
    return None


def _authorize(_request: RouteRequest, _target: RouteTarget) -> None:
    return None


def _validate_request(
    _request: RouteRequest,
    _target: RouteTarget,
    _kwargs: dict[str, Any],
) -> None:
    return None


def _validate_response(
    _request: RouteRequest,
    _target: RouteTarget,
    _response: Any,
) -> None:
    return None


def _cache_lookup(
    _request: RouteRequest,
    _target: RouteTarget,
    _kwargs: dict[str, Any],
) -> Any | None:
    return None


def _cache_store(
    _request: RouteRequest,
    _target: RouteTarget,
    _kwargs: dict[str, Any],
    _response: Any,
) -> None:
    return None


@dataclass(frozen=True)
class RoutingGovernance:
    """Cross-module hooks run at explicit points in the route lifecycle.

    ``enforced`` is false only for isolated tests and deliberately unrestricted
    local compositions. Production consumers should use :meth:`production`,
    which rejects missing authorization and validation boundaries immediately.
    """

    enforced: bool = False
    authorize_route_selection: Callable[[RouteRequest], None] = _authorize_route_selection
    filter_candidates: Callable[
        [RouteRequest, tuple[RouteTarget, ...]], tuple[RouteTarget, ...]
    ] = _filter_candidates
    validate_chain: Callable[[RouteChain], None] = _validate_chain
    authorize: Callable[[RouteRequest, RouteTarget], None] = _authorize
    validate_request: Callable[[RouteRequest, RouteTarget, dict[str, Any]], None] = (
        _validate_request
    )
    validate_response: Callable[[RouteRequest, RouteTarget, Any], None] = _validate_response
    cache_lookup: Callable[[RouteRequest, RouteTarget, dict[str, Any]], Any | None] = _cache_lookup
    cache_store: Callable[[RouteRequest, RouteTarget, dict[str, Any], Any], None] = _cache_store

    def __post_init__(self) -> None:
        if not self.enforced:
            return
        required = {
            "authorize_route_selection": (
                self.authorize_route_selection,
                _authorize_route_selection,
            ),
            "validate_chain": (self.validate_chain, _validate_chain),
            "authorize": (self.authorize, _authorize),
            "validate_request": (self.validate_request, _validate_request),
            "validate_response": (self.validate_response, _validate_response),
        }
        missing = [name for name, (actual, default) in required.items() if actual is default]
        if missing:
            raise ValueError(
                "production routing governance requires explicit " + ", ".join(sorted(missing))
            )

    @classmethod
    def production(
        cls,
        *,
        authorize_route_selection: Callable[[RouteRequest], None],
        validate_chain: Callable[[RouteChain], None],
        authorize: Callable[[RouteRequest, RouteTarget], None],
        validate_request: Callable[[RouteRequest, RouteTarget, dict[str, Any]], None],
        validate_response: Callable[[RouteRequest, RouteTarget, Any], None],
        filter_candidates: Callable[
            [RouteRequest, tuple[RouteTarget, ...]], tuple[RouteTarget, ...]
        ] = _filter_candidates,
        cache_lookup: Callable[
            [RouteRequest, RouteTarget, dict[str, Any]], Any | None
        ] = _cache_lookup,
        cache_store: Callable[
            [RouteRequest, RouteTarget, dict[str, Any], Any], None
        ] = _cache_store,
    ) -> RoutingGovernance:
        """Build a fail-closed production composition with mandatory boundaries."""

        return cls(
            enforced=True,
            authorize_route_selection=authorize_route_selection,
            filter_candidates=filter_candidates,
            validate_chain=validate_chain,
            authorize=authorize,
            validate_request=validate_request,
            validate_response=validate_response,
            cache_lookup=cache_lookup,
            cache_store=cache_store,
        )

    @classmethod
    def unrestricted_for_tests(cls) -> RoutingGovernance:
        """Make an intentionally unrestricted local/test composition explicit."""

        return cls()
