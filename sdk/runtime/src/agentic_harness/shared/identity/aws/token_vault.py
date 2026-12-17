"""Compatibility facade for native AgentCore Identity credentials."""

from agentic_harness.shared.identity.integrations.agentcore.private_key_jwt import (
    PrivateKeyJwtConfiguration,
)
from agentic_harness.shared.identity.integrations.agentcore.token_vault import (
    DEFAULT_TOKEN_VAULT_ID,
    Oauth2CredentialProviderManager,
    OutboundWebIdentityFederation,
    OutboundWebIdentityToken,
    ResourceOauth2Token,
    WorkloadAccessToken,
    WorkloadIdentityManager,
)

__all__ = [
    "DEFAULT_TOKEN_VAULT_ID",
    "Oauth2CredentialProviderManager",
    "PrivateKeyJwtConfiguration",
    "OutboundWebIdentityFederation",
    "OutboundWebIdentityToken",
    "ResourceOauth2Token",
    "WorkloadAccessToken",
    "WorkloadIdentityManager",
]
