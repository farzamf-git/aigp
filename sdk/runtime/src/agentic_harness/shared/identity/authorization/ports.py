"""Provider-neutral resource-authorization ports."""

from typing import Protocol, runtime_checkable

from agentic_harness.shared.identity.authorization.models import (
    AuthorizationDecision,
    AuthorizationRequest,
    InvocationContext,
    ResourceContext,
)


@runtime_checkable
class ResourceContextResolver(Protocol):
    """Resolve host-owned resource metadata used by authorization."""

    def resolve(self, resource_type: str, resource_id: str) -> ResourceContext:
        """Return trusted ownership and classification metadata."""


@runtime_checkable
class InvocationContextResolver(Protocol):
    """Build bounded invocation evidence without embedding framework objects."""

    def resolve(self, request: object) -> InvocationContext:
        """Return generic request, trace, replay, freshness, and risk metadata."""


@runtime_checkable
class Authorizer(Protocol):
    def authorize(self, request: AuthorizationRequest) -> AuthorizationDecision:
        """Return an allow/deny decision; do not raise for a normal deny."""


__all__ = ["Authorizer", "InvocationContextResolver", "ResourceContextResolver"]
