"""Bounded representation of a governed routing abstention."""

from __future__ import annotations

from typing import Any

from agentic_harness.control_plane.routing.errors import NoRouteError

ROUTING_ABSTENTION_TYPE = "routing_abstention"
ROUTING_ABSTENTION_CODE = "NO_GOVERNED_ROUTE"
ROUTING_ABSTENTION_MESSAGE = "No governed inference route was available."


def routing_abstention_response() -> dict[str, dict[str, str]]:
    """Return the exact content-free error envelope allowed across boundaries."""

    return {
        "error": {
            "type": ROUTING_ABSTENTION_TYPE,
            "code": ROUTING_ABSTENTION_CODE,
        }
    }


def is_routing_abstention_response(value: Any) -> bool:
    """Return whether ``value`` is exactly the governed abstention envelope."""

    return isinstance(value, dict) and value == routing_abstention_response()


def remote_routing_abstention() -> NoRouteError:
    """Reconstitute the typed local outcome without remote/provider details."""

    return NoRouteError(ROUTING_ABSTENTION_MESSAGE)


__all__ = [
    "ROUTING_ABSTENTION_CODE",
    "ROUTING_ABSTENTION_MESSAGE",
    "ROUTING_ABSTENTION_TYPE",
    "is_routing_abstention_response",
    "remote_routing_abstention",
    "routing_abstention_response",
]
