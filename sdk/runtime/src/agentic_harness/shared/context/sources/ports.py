"""Extension ports for governed context-source acquisition."""

from __future__ import annotations

from typing import Protocol, runtime_checkable

from agentic_harness.shared.context.sources.contracts import (
    ContextSourceAuthorization,
    ContextSourceBatch,
    ContextSourceDefinition,
    ContextSourceEvidence,
    ContextSourceItem,
    ContextSourceQuery,
    TrustedContextScope,
)


@runtime_checkable
class QueryableContextSource(Protocol):
    """Retrieve normalized context from one provider implementation."""

    def query(
        self,
        definition: ContextSourceDefinition,
        request: ContextSourceQuery,
        scope: TrustedContextScope,
        *,
        policy_decision_ref: str,
    ) -> ContextSourceBatch:
        """Return a provider-neutral batch."""

        ...


@runtime_checkable
class ContextSourceAccessAuthorizer(Protocol):
    """Authorize a source operation before cache or provider access."""

    def authorize(
        self,
        definition: ContextSourceDefinition,
        request: ContextSourceQuery,
        scope: TrustedContextScope,
    ) -> ContextSourceAuthorization:
        """Return a content-free decision."""

        ...


@runtime_checkable
class ContextSourceCache(Protocol):
    """Authorization-aware cache controlled by the Cache capability adapter."""

    def get(
        self,
        definition: ContextSourceDefinition,
        request: ContextSourceQuery,
        scope: TrustedContextScope,
    ) -> ContextSourceBatch | None:
        """Return an authorized cached batch or ``None``."""

        ...

    def put(
        self,
        definition: ContextSourceDefinition,
        request: ContextSourceQuery,
        scope: TrustedContextScope,
        batch: ContextSourceBatch,
    ) -> None:
        """Store one authorized result."""

        ...


@runtime_checkable
class ContextSourceBudget(Protocol):
    """Reserve and settle bounded source capacity around provider invocation."""

    def reserve(
        self,
        definition: ContextSourceDefinition,
        request: ContextSourceQuery,
        scope: TrustedContextScope,
    ) -> object | None:
        """Return a host-owned reservation or raise before provider dispatch."""

        ...

    def complete(
        self,
        reservation: object | None,
        definition: ContextSourceDefinition,
        request: ContextSourceQuery,
        scope: TrustedContextScope,
        batch: ContextSourceBatch,
    ) -> None:
        """Settle one dispatched provider request."""

        ...

    def fail(
        self,
        reservation: object | None,
        definition: ContextSourceDefinition,
        request: ContextSourceQuery,
        scope: TrustedContextScope,
        error: BaseException,
    ) -> None:
        """Settle or release a failed provider request without replaying it."""

        ...


@runtime_checkable
class ContextSourceScanner(Protocol):
    """Scan one transient provider item before release."""

    def violations(
        self,
        definition: ContextSourceDefinition,
        item: ContextSourceItem,
    ) -> tuple[str, ...]:
        """Return content-free violation codes."""

        ...


@runtime_checkable
class ContextSourceEvidenceHook(Protocol):
    """Receive content-free source lifecycle evidence."""

    def record(self, evidence: ContextSourceEvidence) -> object | None:
        """Record one source decision."""

        ...


__all__ = [
    "ContextSourceAccessAuthorizer",
    "ContextSourceBudget",
    "ContextSourceCache",
    "ContextSourceEvidenceHook",
    "ContextSourceScanner",
    "QueryableContextSource",
]
