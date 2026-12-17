"""Compatibility facade for DynamoDB Identity adapters."""

from agentic_harness.shared.identity.integrations.aws.dynamodb import (
    DynamoDBAuditOutboxSink,
    DynamoDBAuthorityTransactionWriter,
    DynamoDBRunAuthorityStore,
    InMemoryRunAuthorityStore,
)

__all__ = [
    "DynamoDBAuditOutboxSink",
    "DynamoDBAuthorityTransactionWriter",
    "DynamoDBRunAuthorityStore",
    "InMemoryRunAuthorityStore",
]
