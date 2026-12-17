"""Same-target retry policy with bounded jitter and provider back-pressure.

This is the *cross-provider* retry budget layered ABOVE boto3's own adaptive
retry (which handles transient Bedrock errors at the SDK level). The policy
decides whether an exception is worth retrying the SAME target, using the Bedrock
error classification (retry throttling/timeout/service-unavailable/internal;
never retry validation/access-denied/not-found), and computes a jittered backoff
delay so a burst of retries does not amplify load on a degraded system
(full-jitter, per the AWS Builders' Library guidance).

Grounded in: AWS Well-Architected (limit retries, exponential backoff + jitter),
the AWS Builders' Library "Timeouts, retries, and backoff with jitter", and the
Amazon Bedrock retryable-error classification.
"""

from __future__ import annotations

import random
from dataclasses import dataclass, field

# Exception TYPE NAMES treated as retryable (matched by class name so we don't
# import botocore). Mirrors the Bedrock retryable set.
_RETRYABLE_NAMES = frozenset(
    {
        "ThrottlingException",
        "ModelTimeoutException",
        "ServiceUnavailableException",
        "InternalServerException",
        "ModelNotReadyException",
        "GatewayThrottledError",
        "ConnectionError",
        "ReadTimeoutError",
        "ConnectTimeoutError",
    }
)
# Never retry these — retrying will not help.
_NON_RETRYABLE_NAMES = frozenset(
    {
        "ValidationException",
        "AccessDeniedException",
        "ResourceNotFoundException",
        "ValueError",
        "KeyError",
    }
)


def is_retryable(exc: Exception, *, extra_retryable: frozenset[str] = frozenset()) -> bool:
    """Return True when ``exc`` is worth retrying the same target.

    Classified by exception class name (and its bases) against the Bedrock
    retryable/non-retryable sets. Unknown errors default to NOT retryable
    (fail-safe: prefer failover over blind same-target retries).
    """
    names = {t.__name__ for t in type(exc).__mro__}
    if names & _NON_RETRYABLE_NAMES:
        return False
    if names & (_RETRYABLE_NAMES | extra_retryable):
        return True
    return False


@dataclass(frozen=True)
class RetryPolicy:
    """Bounded exponential backoff with full jitter.

    Parameters
    ----------
    max_attempts:
        Total attempts against one target (1 = no retry).
    base_delay / max_delay:
        Backoff bounds in seconds; delay = uniform(0, min(max_delay, base*2**n)).
    extra_retryable:
        Additional exception class names to treat as retryable.
    """

    max_attempts: int = 3
    base_delay: float = 0.2
    max_delay: float = 10.0
    extra_retryable: frozenset[str] = field(default_factory=frozenset)

    def should_retry(self, exc: Exception, attempt: int) -> bool:
        """True when ``attempt`` (1-based) may be followed by another try."""
        if attempt >= self.max_attempts:
            return False
        return is_retryable(exc, extra_retryable=self.extra_retryable)

    def backoff(self, attempt: int, *, rng: random.Random | None = None) -> float:
        """Full-jitter delay in seconds before retry ``attempt`` (1-based)."""
        ceiling = min(self.max_delay, self.base_delay * (2 ** max(0, attempt - 1)))
        r = rng or random
        return r.uniform(0.0, ceiling)

    def backoff_for(
        self,
        exc: Exception,
        attempt: int,
        *,
        rng: random.Random | None = None,
    ) -> float:
        """Honor a bounded provider ``Retry-After`` before falling back to jitter."""

        retry_after = getattr(exc, "retry_after_seconds", None)
        if isinstance(retry_after, (int, float)) and retry_after >= 0:
            return min(float(retry_after), self.max_delay)
        return self.backoff(attempt, rng=rng)
