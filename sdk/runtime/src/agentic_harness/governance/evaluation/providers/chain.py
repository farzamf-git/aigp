"""Provider failover for evaluation runs.

Quality failures are authoritative and never trigger failover. Failover is only
used when a provider cannot produce a result because its service, credentials,
configuration, or result transport is unavailable.
"""

from __future__ import annotations

from collections.abc import Callable, Iterable, Sequence
from typing import Any

from pydantic import Field

from agentic_harness.governance.evaluation.contracts.immutability import (
    DeepImmutableSchema as ImmutableSchema,
)
from agentic_harness.governance.evaluation.contracts.models import EvaluationRun
from agentic_harness.governance.evaluation.providers.errors import EvaluationProviderUnavailable

ProviderRunner = Callable[[], Iterable[EvaluationRun]]
AttemptObserver = Callable[["ProviderAttempt"], None]


class ProviderAttempt(ImmutableSchema):
    """Bounded evidence for one provider attempt."""

    provider: str = Field(min_length=1)
    succeeded: bool
    error_type: str | None = None


class ProviderOutcome(ImmutableSchema):
    """Evaluation runs selected by the ordered provider chain."""

    provider: str = Field(min_length=1)
    runs: tuple[EvaluationRun, ...]
    degraded: bool
    attempts: tuple[ProviderAttempt, ...]


class EvaluationProvidersUnavailable(RuntimeError):
    """Raised when no configured provider can produce an evaluation result."""

    def __init__(self, attempts: Sequence[ProviderAttempt]) -> None:
        self.attempts = tuple(attempts)
        providers = ", ".join(attempt.provider for attempt in attempts)
        super().__init__(f"no evaluation provider produced a result: {providers}")


def run_provider_chain(
    providers: Sequence[tuple[str, ProviderRunner]],
    *,
    observe: AttemptObserver | None = None,
) -> ProviderOutcome:
    """Run providers in order and return the first complete result.

    Provider exceptions are intentionally converted into bounded attempt
    evidence so the next provider can run. Error messages are not retained
    because AWS errors may contain account, role, or resource identifiers.
    """

    attempts: list[ProviderAttempt] = []
    for index, (provider, run) in enumerate(providers):
        try:
            runs = tuple(run())
            if not runs:
                raise EvaluationProviderUnavailable("provider returned no evaluation runs")
        except EvaluationProviderUnavailable as error:
            attempt = ProviderAttempt(
                provider=provider,
                succeeded=False,
                error_type=type(error).__name__,
            )
            attempts.append(attempt)
            if observe is not None:
                observe(attempt)
            continue

        attempt = ProviderAttempt(provider=provider, succeeded=True)
        attempts.append(attempt)
        if observe is not None:
            observe(attempt)
        attributes: dict[str, Any] = {
            "evaluation_provider": provider,
            "evaluation_degraded": index > 0,
            "evaluation_attempts": tuple(item.model_dump(mode="json") for item in attempts),
        }
        enriched = tuple(
            item.model_copy(update={"attributes": {**item.attributes, **attributes}})
            for item in runs
        )
        return ProviderOutcome(
            provider=provider,
            runs=enriched,
            degraded=index > 0,
            attempts=tuple(attempts),
        )

    raise EvaluationProvidersUnavailable(attempts)
