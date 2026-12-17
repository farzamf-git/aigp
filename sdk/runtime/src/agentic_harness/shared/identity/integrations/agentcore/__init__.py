"""Native AgentCore Identity context and credential integrations."""

from agentic_harness.shared.identity.integrations.agentcore.context import (
    identity_from_agentcore_context,
    outbound_agentcore_headers,
)
from agentic_harness.shared.identity.integrations.agentcore.private_key_jwt import (
    PrivateKeyJwtConfiguration,
)
from agentic_harness.shared.identity.integrations.agentcore.token_vault import (
    DEFAULT_TOKEN_VAULT_ID,
    Oauth2CredentialProviderManager,
    OutboundWebIdentityFederation,
    OutboundWebIdentityToken,
    ResourceOauth2Token,
    TokenVaultGatewaySigner,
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
    "TokenVaultGatewaySigner",
    "WorkloadAccessToken",
    "WorkloadIdentityManager",
    "identity_from_agentcore_context",
    "outbound_agentcore_headers",
]
