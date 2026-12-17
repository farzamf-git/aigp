"""Optional AWS adapters for the Identity capability."""

from agentic_harness.shared.identity.integrations.aws.audit import FirehoseAuditSink
from agentic_harness.shared.identity.integrations.aws.clients import AwsClientOptions
from agentic_harness.shared.identity.integrations.aws.dynamodb import (
    DynamoDBAuditOutboxSink,
    DynamoDBAuthorityTransactionWriter,
    DynamoDBRunAuthorityStore,
    InMemoryRunAuthorityStore,
)
from agentic_harness.shared.identity.integrations.aws.sigv4 import sign_request
from agentic_harness.shared.identity.integrations.aws.verified_permissions import (
    VerifiedPermissionsAuthorizer,
    VerifiedPermissionsSchema,
)
from agentic_harness.shared.identity.integrations.aws.workload import AwsWorkloadResolver

__all__ = [
    "AwsClientOptions",
    "AwsWorkloadResolver",
    "DynamoDBAuditOutboxSink",
    "DynamoDBAuthorityTransactionWriter",
    "DynamoDBRunAuthorityStore",
    "FirehoseAuditSink",
    "InMemoryRunAuthorityStore",
    "VerifiedPermissionsAuthorizer",
    "VerifiedPermissionsSchema",
    "sign_request",
]
