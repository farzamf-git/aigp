"""Fencing-token validation."""

from agentic_harness.execution.durable.errors import StaleFencingTokenError


def require_current_fencing_token(expected: int, supplied: int) -> None:
    """Reject stale workers even if their earlier lease once looked valid."""

    if supplied != expected:
        raise StaleFencingTokenError(f"stale fencing token {supplied}; current token is {expected}")


__all__ = ["require_current_fencing_token"]
