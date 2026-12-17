"""Typed provider failures that are eligible for governed evaluation failover."""

from __future__ import annotations


class EvaluationProviderError(RuntimeError):
    """Base class for failures produced by a managed evaluation provider."""


class EvaluationProviderUnavailable(EvaluationProviderError):
    """The provider cannot currently execute a valid evaluation."""


class EvaluationProviderRetryable(EvaluationProviderUnavailable):
    """A transient provider failure that may be retried or failed over."""


class EvaluationProviderResultInvalid(EvaluationProviderError):
    """The provider returned incomplete, stale, or unbound evidence."""


__all__ = [
    "EvaluationProviderError",
    "EvaluationProviderResultInvalid",
    "EvaluationProviderRetryable",
    "EvaluationProviderUnavailable",
]
