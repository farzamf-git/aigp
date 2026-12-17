"""Small adapters for application-owned and provider-owned context sources."""

from __future__ import annotations

from collections.abc import Callable, Iterable

from agentic_harness.shared.context.contracts import ContextCompilationPlan, ContextFragment


class CallableContextSource:
    """Adapt a host callable to the reusable source port."""

    def __init__(
        self,
        loader: Callable[[ContextCompilationPlan], Iterable[ContextFragment]],
    ) -> None:
        self._loader = loader

    def fragments(self, plan: ContextCompilationPlan) -> Iterable[ContextFragment]:
        return self._loader(plan)


class AllowAllContextAuthorizer:
    """Explicit local/testing authorizer; production should inject policy."""

    def authorize(self, manifest, fragment) -> bool:
        return True


__all__ = ["AllowAllContextAuthorizer", "CallableContextSource"]
