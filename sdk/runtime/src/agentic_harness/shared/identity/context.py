"""Identity context model and async-safe current-execution binding."""

from __future__ import annotations

from collections.abc import Iterator
from contextlib import contextmanager
from contextvars import ContextVar, Token

from agentic_harness.shared.contracts import ImmutableSchema
from agentic_harness.shared.identity.actors.models import AgentIdentity, WorkloadIdentity
from agentic_harness.shared.identity.authentication.models import PrincipalIdentity
from agentic_harness.shared.identity.delegation.models import JobIdentity


class IdentityContext(ImmutableSchema):
    """The four independently established identity layers."""

    principal: PrincipalIdentity | None = None
    agent: AgentIdentity | None = None
    workload: WorkloadIdentity | None = None
    job: JobIdentity | None = None
    request_id: str | None = None
    delegation_ref: str | None = None

    def with_agent(self, agent: AgentIdentity) -> IdentityContext:
        return self.model_copy(update={"agent": agent})

    def with_workload(self, workload: WorkloadIdentity) -> IdentityContext:
        return self.model_copy(update={"workload": workload})

    def with_job(self, job: JobIdentity) -> IdentityContext:
        return self.model_copy(update={"job": job})


_CURRENT_IDENTITY: ContextVar[IdentityContext | None] = ContextVar(
    "agentic_identity_context", default=None
)


def current_identity(*, required: bool = False) -> IdentityContext | None:
    """Return the current request/job identity, optionally requiring one."""
    value = _CURRENT_IDENTITY.get()
    if required and value is None:
        from agentic_harness.shared.identity.errors import AuthenticationError

        raise AuthenticationError("identity context is required at this boundary")
    return value


def set_current_identity(identity: IdentityContext | None) -> Token:
    """Set identity in the current context and return a reset token."""
    return _CURRENT_IDENTITY.set(identity)


def reset_current_identity(token: Token) -> None:
    """Restore the identity value that preceded ``set_current_identity``."""
    _CURRENT_IDENTITY.reset(token)


@contextmanager
def identity_scope(identity: IdentityContext | None) -> Iterator[IdentityContext | None]:
    """Bind identity for one request, activity, runtime, or tool call."""
    token = set_current_identity(identity)
    try:
        yield identity
    finally:
        reset_current_identity(token)
