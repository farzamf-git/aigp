"""Compatibility facade for inbound authentication helpers."""

from agentic_harness.shared.identity.authentication.inbound import (
    authenticate_api_key,
    authenticate_workload,
)

__all__ = ["authenticate_api_key", "authenticate_workload"]
