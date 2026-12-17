"""Compatibility facade for ownership-based Identity ports."""

from agentic_harness.shared.identity.actors.ports import ActorAttestor
from agentic_harness.shared.identity.audit.ports import AuditSink, MetricSink
from agentic_harness.shared.identity.authentication.ports import (
    PrincipalAuthenticator,
    PrincipalMapper,
    SecurityDomainMapper,
)
from agentic_harness.shared.identity.authorization.ports import (
    Authorizer,
    InvocationContextResolver,
    ResourceContextResolver,
)
from agentic_harness.shared.identity.delegation.ports import RunAuthorityStore

__all__ = [
    "ActorAttestor",
    "AuditSink",
    "Authorizer",
    "InvocationContextResolver",
    "MetricSink",
    "PrincipalAuthenticator",
    "PrincipalMapper",
    "ResourceContextResolver",
    "RunAuthorityStore",
    "SecurityDomainMapper",
]
