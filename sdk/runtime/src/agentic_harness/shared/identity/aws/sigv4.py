"""Compatibility facade for AWS SigV4 signing."""

from agentic_harness.shared.identity.integrations.aws.sigv4 import sign_request

__all__ = ["sign_request"]
