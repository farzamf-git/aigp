"""Provider-neutral tenant, actor, session, and namespace isolation."""

from __future__ import annotations

from pydantic import Field

from agentic_harness.execution.memory.contracts.models import (
    MemoryAuthorizationRequest,
    MemoryResourceType,
)
from agentic_harness.execution.memory.errors import MemoryAuthorizationError
from agentic_harness.shared.contracts import ImmutableSchema


class MemoryIsolationPolicy(ImmutableSchema):
    """Fail-closed scope checks usable with or without an Identity provider.

    The host supplies opaque scope values in ``MemoryAccessContext``. This
    policy never resolves principals or credentials and therefore remains
    independent from Cognito, enterprise IdPs, AgentCore Identity, or local
    authentication.
    """

    require_tenant_scope: bool = True
    require_actor_scope: bool = True
    require_session_scope: bool = False
    tenant_namespace_root: str = "/tenants"
    shared_namespace_prefixes: tuple[str, ...] = Field(default=())

    def authorize(self, request: MemoryAuthorizationRequest) -> None:
        """Raise before the provider effect when any declared scope mismatches."""

        context = request.context
        if context is None:
            raise MemoryAuthorizationError("memory access context is required")

        if request.actor_id is not None and self.require_actor_scope:
            if not context.actor_scope or request.actor_id != context.actor_scope:
                raise MemoryAuthorizationError("memory actor scope mismatch")

        if request.session_id is not None and self.require_session_scope:
            if not context.session_scope or request.session_id != context.session_scope:
                raise MemoryAuthorizationError("memory session scope mismatch")

        namespace = request.namespace or request.namespace_path
        if namespace is None:
            if self.require_tenant_scope and request.resource_type in {
                MemoryResourceType.NAMESPACE,
                MemoryResourceType.RECORD,
                MemoryResourceType.REVISION,
            }:
                raise MemoryAuthorizationError(
                    "tenant-scoped memory operations require a namespace"
                )
            return

        normalized = f"{namespace.rstrip('/')}/"
        if any(
            normalized.startswith(f"{prefix.rstrip('/')}/")
            for prefix in self.shared_namespace_prefixes
        ):
            return
        if not self.require_tenant_scope:
            return
        if not context.tenant_scope:
            raise MemoryAuthorizationError("tenant memory scope is required")
        expected = f"{self.tenant_namespace_root.rstrip('/')}/{context.tenant_scope}/"
        if not normalized.startswith(expected):
            raise MemoryAuthorizationError("memory namespace tenant scope mismatch")


__all__ = ["MemoryIsolationPolicy"]
