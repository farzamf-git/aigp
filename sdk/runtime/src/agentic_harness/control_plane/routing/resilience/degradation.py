"""Typed terminal degradation after a governed route chain is exhausted.

When a route chain is exhausted, a :class:`DegradationPolicy` provides a final,
defined result instead of propagating an exception — the last rung of the ladder
(preferred model -> cheaper model -> cached/prior result -> canned fallback).
The earlier rungs (cheaper models) are expressed as extra targets in the route
chain; this policy is the *terminal* rung: it turns exhaustion into a
:class:`DegradedResponse` (e.g. a cached answer or a safe canned payload), or
returns ``None`` to let the engine raise.

The fallback is produced by an injected ``fallback`` callable so the policy holds
no application content (a consumer app might return an escalate-to-human payload).
"""

from __future__ import annotations

from collections.abc import Callable

from agentic_harness.control_plane.routing.plans.models import DegradedResponse, RouteRequest


class DegradationPolicy:
    """Terminal graceful-degradation rung for an exhausted route chain.

    ``fallback(request, last_error) -> payload | None``: return a payload to
    degrade to (wrapped as a :class:`DegradedResponse`), or ``None`` to decline
    (the engine then raises). Defaults to declining (no degradation).
    """

    def __init__(
        self,
        fallback: Callable[[RouteRequest, Exception | None], object | None] | None = None,
        *,
        reason: str = "all_targets_failed",
    ) -> None:
        self._fallback = fallback
        self._reason = reason

    def degrade(
        self, request: RouteRequest, last_error: Exception | None
    ) -> DegradedResponse | None:
        if self._fallback is None:
            return None
        payload = self._fallback(request, last_error)
        if payload is None:
            return None
        return DegradedResponse(payload=payload, reason=self._reason)
