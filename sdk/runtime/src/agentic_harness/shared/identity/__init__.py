"""Reusable identity and authorization primitives for agentic applications."""

from agentic_harness.shared.identity.actors import (
    ActorAttestor,
    ActorBinding,
    AgentIdentity,
    WorkloadIdentity,
    WorkloadKind,
)
from agentic_harness.shared.identity.audit import AuditEvent, HumanApproval
from agentic_harness.shared.identity.audit.evidence import (
    IdentityEvidenceProvider,
    IdentityEvidencePublisher,
)
from agentic_harness.shared.identity.authentication import (
    AuthenticationEvidence,
    IdentityProviderKind,
    PrincipalIdentity,
    PrincipalType,
)
from agentic_harness.shared.identity.authentication.claims import (
    OidcClaimNormalizer,
    StaticSecurityDomainMapper,
)
from agentic_harness.shared.identity.authentication.inbound import (
    authenticate_api_key,
    authenticate_workload,
)
from agentic_harness.shared.identity.authentication.oidc import OidcTokenVerifier
from agentic_harness.shared.identity.authentication.ports import (
    PrincipalAuthenticator,
    PrincipalMapper,
    SecurityDomainMapper,
)
from agentic_harness.shared.identity.authorization import (
    AuthorizationDecision,
    AuthorizationRequest,
    DecisionEffect,
    InvocationContext,
    InvocationContextResolver,
    ResourceContext,
    ResourceContextResolver,
    TargetIdentityRequirements,
)
from agentic_harness.shared.identity.authorization.service import (
    AuthorizationRoute,
    CompositeAuthorizer,
    ContextAuthorizer,
    IdentityService,
    RoutingAuthorizer,
    RunAuthorityAuthorizer,
    StaticAuthorizer,
)
from agentic_harness.shared.identity.config import (
    BaseAuthConfig,
    BaseCognitoAuthConfig,
    BaseOidcAuthConfig,
    BaseWorkloadAuthConfig,
    EnforcementMode,
    IdentityConfig,
    OidcConfig,
)
from agentic_harness.shared.identity.context import (
    IdentityContext,
    current_identity,
    identity_scope,
    reset_current_identity,
    set_current_identity,
)
from agentic_harness.shared.identity.delegation import (
    ActorPermissionScope,
    ActorScopedGrant,
    AuthorityStatus,
    JobIdentity,
    RunAuthority,
)
from agentic_harness.shared.identity.delegation.restoration import (
    AuthorityIdentityResolver,
    AuthorityPrincipalFactory,
    delegated_authority_principal,
)
from agentic_harness.shared.identity.delegation.system import (
    SystemAuthorityPolicy,
    SystemWorkloadAuthorityScope,
)
from agentic_harness.shared.identity.errors import (
    AuditWriteError,
    AuthenticationError,
    AuthorityResolutionError,
    AuthorizationDenied,
    IdentityConfigurationError,
    IdentityError,
    PropagationError,
)
from agentic_harness.shared.identity.integrations.gateway.actions import (
    API_INVOKE_ACTION,
    TOOL_INVOKE_ACTION,
    TOOL_LIST_ACTION,
    http_authorization,
    mcp_authorization,
)

__all__ = [
    "ActorBinding",
    "ActorPermissionScope",
    "ActorScopedGrant",
    "ActorAttestor",
    "AgentIdentity",
    "API_INVOKE_ACTION",
    "AuditEvent",
    "AuditWriteError",
    "AuthenticationError",
    "AuthenticationEvidence",
    "AuthorityIdentityResolver",
    "AuthorityPrincipalFactory",
    "AuthorityResolutionError",
    "AuthorityStatus",
    "BaseAuthConfig",
    "BaseCognitoAuthConfig",
    "BaseOidcAuthConfig",
    "BaseWorkloadAuthConfig",
    "AuthorizationDecision",
    "AuthorizationDenied",
    "AuthorizationRequest",
    "AuthorizationRoute",
    "CompositeAuthorizer",
    "ContextAuthorizer",
    "DecisionEffect",
    "EnforcementMode",
    "HumanApproval",
    "IdentityConfig",
    "IdentityConfigurationError",
    "IdentityContext",
    "IdentityError",
    "IdentityEvidenceProvider",
    "IdentityEvidencePublisher",
    "IdentityProviderKind",
    "IdentityService",
    "JobIdentity",
    "InvocationContext",
    "InvocationContextResolver",
    "OidcConfig",
    "OidcClaimNormalizer",
    "OidcTokenVerifier",
    "PrincipalIdentity",
    "PrincipalAuthenticator",
    "PrincipalMapper",
    "PrincipalType",
    "PropagationError",
    "ResourceContext",
    "ResourceContextResolver",
    "SecurityDomainMapper",
    "RunAuthority",
    "RoutingAuthorizer",
    "RunAuthorityAuthorizer",
    "StaticAuthorizer",
    "StaticSecurityDomainMapper",
    "SystemAuthorityPolicy",
    "SystemWorkloadAuthorityScope",
    "TOOL_INVOKE_ACTION",
    "TOOL_LIST_ACTION",
    "TargetIdentityRequirements",
    "WorkloadIdentity",
    "WorkloadKind",
    "authenticate_api_key",
    "authenticate_workload",
    "current_identity",
    "delegated_authority_principal",
    "identity_scope",
    "http_authorization",
    "mcp_authorization",
    "reset_current_identity",
    "set_current_identity",
]
