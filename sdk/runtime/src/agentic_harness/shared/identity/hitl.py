"""Compatibility facade for reviewer-identity authorization helpers."""

from agentic_harness.shared.identity.authorization.hitl import (
    build_human_approval,
    digest_rationale,
    require_human_reviewer,
)

__all__ = ["build_human_approval", "digest_rationale", "require_human_reviewer"]
