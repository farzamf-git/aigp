"""Retry/dead-letter decision policy."""

from __future__ import annotations

from dataclasses import dataclass


@dataclass(frozen=True, slots=True)
class RetryDecision:
    retry: bool
    dead_letter: bool


def retry_decision(
    *,
    attempt: int,
    maximum_attempts: int,
    retryable: bool,
) -> RetryDecision:
    """Apply a bounded per-step retry policy."""

    exhausted = attempt >= maximum_attempts
    return RetryDecision(
        retry=retryable and not exhausted,
        dead_letter=exhausted or not retryable,
    )


__all__ = ["RetryDecision", "retry_decision"]
