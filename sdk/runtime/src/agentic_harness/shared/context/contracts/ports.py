"""Structural extension ports for context sources, authorization, and tactics."""

from __future__ import annotations

from collections.abc import Iterable
from typing import Protocol, runtime_checkable

from agentic_harness.shared.context.contracts.models import (
    ContextCompilationPlan,
    ContextFragment,
    DelegationManifest,
)


@runtime_checkable
class ContextSource(Protocol):
    """Load typed fragments without coupling the compiler to a provider."""

    def fragments(self, plan: ContextCompilationPlan) -> Iterable[ContextFragment]:
        """Return candidate fragments for ``plan``."""

        ...


@runtime_checkable
class ContextAuthorizer(Protocol):
    """Authorize one candidate fragment for one exact destination."""

    def authorize(self, manifest: DelegationManifest, fragment: ContextFragment) -> bool:
        """Return ``True`` only when the fragment may cross the boundary."""

        ...


@runtime_checkable
class ContextContentScanner(Protocol):
    """Detect content that must not cross a destination boundary."""

    def violations(self, fragment: ContextFragment) -> tuple[str, ...]:
        """Return content-free reason codes."""

        ...


__all__ = ["ContextAuthorizer", "ContextContentScanner", "ContextSource"]
