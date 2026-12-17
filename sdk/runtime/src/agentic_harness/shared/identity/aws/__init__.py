"""Compatibility facade for Identity AWS and AgentCore adapters."""

from agentic_harness.shared.identity.integrations.agentcore import (
    DEFAULT_TOKEN_VAULT_ID,
    Oauth2CredentialProviderManager,
    PrivateKeyJwtConfiguration,
    ResourceOauth2Token,
    WorkloadAccessToken,
    WorkloadIdentityManager,
)
from agentic_harness.shared.identity.integrations.aws import (
    AwsClientOptions,
    AwsWorkloadResolver,
    DynamoDBAuditOutboxSink,
    DynamoDBAuthorityTransactionWriter,
    DynamoDBRunAuthorityStore,
    FirehoseAuditSink,
    InMemoryRunAuthorityStore,
    VerifiedPermissionsAuthorizer,
    VerifiedPermissionsSchema,
    sign_request,
)

__all__ = [
    "DynamoDBAuthorityTransactionWriter",
    "DEFAULT_TOKEN_VAULT_ID",
    "AwsClientOptions",
    "AwsWorkloadResolver",
    "DynamoDBAuditOutboxSink",
    "DynamoDBRunAuthorityStore",
    "FirehoseAuditSink",
    "InMemoryRunAuthorityStore",
    "Oauth2CredentialProviderManager",
    "PrivateKeyJwtConfiguration",
    "ResourceOauth2Token",
    "VerifiedPermissionsAuthorizer",
    "VerifiedPermissionsSchema",
    "WorkloadAccessToken",
    "WorkloadIdentityManager",
    "sign_request",
]
