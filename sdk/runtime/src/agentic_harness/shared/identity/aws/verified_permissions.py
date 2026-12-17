"""Compatibility facade for Amazon Verified Permissions."""

from agentic_harness.shared.identity.integrations.aws.verified_permissions import (
    VerifiedPermissionsAuthorizer,
    VerifiedPermissionsSchema,
)

__all__ = ["VerifiedPermissionsAuthorizer", "VerifiedPermissionsSchema"]
