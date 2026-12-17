"""Compatibility facade for the ownership-based Identity model modules."""

from agentic_harness.shared.identity.actors.models import (
    ActorBinding,
    AgentIdentity,
    WorkloadIdentity,
    WorkloadKind,
)
from agentic_harness.shared.identity.audit.models import AuditEvent, HumanApproval
from agentic_harness.shared.identity.authentication.models import (
    AuthenticationEvidence,
    IdentityProviderKind,
    PrincipalIdentity,
    PrincipalType,
)
from agentic_harness.shared.identity.authorization.models import (
    AuthorizationDecision,
    AuthorizationRequest,
    DecisionEffect,
    InvocationContext,
    ResourceContext,
)
from agentic_harness.shared.identity.context import IdentityContext
from agentic_harness.shared.identity.delegation.models import (
    ActorPermissionScope,
    ActorScopedGrant,
    AuthorityStatus,
    JobIdentity,
    RunAuthority,
)

__all__ = [
    "ActorBinding",
    "ActorPermissionScope",
    "ActorScopedGrant",
    "AgentIdentity",
    "AuditEvent",
    "AuthenticationEvidence",
    "AuthorityStatus",
    "AuthorizationDecision",
    "AuthorizationRequest",
    "DecisionEffect",
    "HumanApproval",
    "IdentityContext",
    "IdentityProviderKind",
    "InvocationContext",
    "JobIdentity",
    "PrincipalIdentity",
    "PrincipalType",
    "ResourceContext",
    "RunAuthority",
    "WorkloadIdentity",
    "WorkloadKind",
]
