"""Payload-free Registry target evidence through structural host hooks.

This integration owns the seam between Registry lifecycle/discovery and a
host-provided telemetry sink. It deliberately depends only on Contracts
protocols: the Registry capability never imports an observability implementation.
"""

from __future__ import annotations

from typing import Protocol, runtime_checkable
from uuid import uuid4

from agentic_harness.shared.contracts import EvidenceEnvelope, SafeReference, TelemetrySink


@runtime_checkable
class RegistryTelemetryHook(Protocol):
    """Structural hook for catalog and discovery target evidence."""

    def target(
        self,
        event_type: str,
        *,
        target_kind: str,
        target_name: str | None,
        source: str,
        outcome: str,
        version: str | None = None,
        identity_required: bool = False,
        contracts_required: bool = False,
        telemetry_required: bool = False,
        audit_required: bool = False,
        reason_code: str | None = None,
        references: tuple[SafeReference, ...] = (),
    ) -> EvidenceEnvelope | None:
        """Record target metadata without requests, responses, queries, or ARNs."""

        ...


class RegistryTargetEvidence:
    """Contracts-based adapter for Registry target telemetry."""

    def __init__(
        self,
        sink: TelemetrySink | None = None,
        *,
        producer: str = "agentic.registry",
    ) -> None:
        self._sink = sink
        self._producer = producer

    def target(
        self,
        event_type: str,
        *,
        target_kind: str,
        target_name: str | None,
        source: str,
        outcome: str,
        version: str | None = None,
        identity_required: bool = False,
        contracts_required: bool = False,
        telemetry_required: bool = False,
        audit_required: bool = False,
        reason_code: str | None = None,
        references: tuple[SafeReference, ...] = (),
    ) -> EvidenceEnvelope:
        """Build and best-effort publish one payload-free target event."""

        envelope = EvidenceEnvelope.from_mapping(
            event_id=f"registry-{uuid4().hex}",
            event_type=event_type,
            producer=self._producer,
            attributes={
                "target_kind": target_kind,
                "target_name": target_name,
                "source": source,
                "outcome": outcome,
                "version": version,
                "identity_required": identity_required,
                "contracts_required": contracts_required,
                "telemetry_required": telemetry_required,
                "audit_required": audit_required,
                "reason_code": reason_code,
            },
            references=references,
        )
        if self._sink is not None:
            try:
                self._sink.event(envelope)
            except Exception:  # noqa: BLE001 - telemetry cannot alter discovery.
                pass
        return envelope


def emit_target(
    hook: RegistryTelemetryHook | None,
    event_type: str,
    **fields: object,
) -> None:
    """Invoke an optional structural hook without changing Registry behavior."""

    if hook is None:
        return
    try:
        hook.target(event_type, **fields)  # type: ignore[arg-type]
    except Exception:  # noqa: BLE001 - telemetry hooks are always fail-open.
        return


__all__ = [
    "RegistryTargetEvidence",
    "RegistryTelemetryHook",
    "emit_target",
]
