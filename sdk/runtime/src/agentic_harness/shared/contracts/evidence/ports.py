"""Structural ports for producing and recording safe evidence."""

from __future__ import annotations

from typing import Protocol, runtime_checkable

from agentic_harness.shared.contracts.evidence.models import EvidenceEnvelope, SafeReference


@runtime_checkable
class ReferenceFactory(Protocol):
    """Produce opaque references with implementation-owned key material."""

    def reference(self, *, purpose: str, kind: str, value: str) -> SafeReference:
        """Return a purpose-separated safe reference for ``value``."""

        ...


@runtime_checkable
class TelemetrySink(Protocol):
    """Best-effort operational evidence destination."""

    def event(self, evidence: EvidenceEnvelope) -> None:
        """Record one operational evidence event."""

        ...


@runtime_checkable
class AuditSink(Protocol):
    """Durable audit evidence destination."""

    def append(self, evidence: EvidenceEnvelope) -> None:
        """Append one audit evidence event."""

        ...


__all__ = ["AuditSink", "ReferenceFactory", "TelemetrySink"]
