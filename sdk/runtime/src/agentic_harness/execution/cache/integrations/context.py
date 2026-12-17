"""One reusable injection point for authorization, evidence, and telemetry."""

from __future__ import annotations

from dataclasses import dataclass

from agentic_harness.execution.cache.contracts.protocols import (
    CacheAuthorizer,
    CacheEventHook,
    CacheEvidenceProvider,
)


@dataclass(frozen=True, slots=True)
class CacheIntegration:
    """Host-owned controls shared by exact and semantic cache services.

    The integration contains callables only; it neither imports nor owns an
    identity, policy, or observability implementation.
    """

    authorize: CacheAuthorizer
    evidence_provider: CacheEvidenceProvider
    event_hook: CacheEventHook

    def __post_init__(self) -> None:
        for name in ("authorize", "evidence_provider", "event_hook"):
            if not callable(getattr(self, name)):
                raise TypeError(f"cache integration {name} must be callable")
