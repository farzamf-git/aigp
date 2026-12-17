"""Compatibility facade for AWS observability investigation queries."""

from agentic_harness.shared.observability.integrations.aws.queries import (
    AUTHORIZATION_DECISIONS,
    CLOUDTRAIL_REQUEST_JOIN,
    IDENTITY_CONTINUITY_GAPS,
    JOURNEY_TIMELINE,
    QUERY_CATALOG,
    QueryBackend,
    QueryDefinition,
    QueryParameter,
    QueryParameterKind,
    query_definition,
)

__all__ = [
    "AUTHORIZATION_DECISIONS",
    "CLOUDTRAIL_REQUEST_JOIN",
    "IDENTITY_CONTINUITY_GAPS",
    "JOURNEY_TIMELINE",
    "QUERY_CATALOG",
    "QueryBackend",
    "QueryDefinition",
    "QueryParameter",
    "QueryParameterKind",
    "query_definition",
]
