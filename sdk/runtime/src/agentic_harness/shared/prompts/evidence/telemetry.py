"""Payload-free prompt lifecycle evidence through structural host hooks."""

from __future__ import annotations

from typing import Protocol, runtime_checkable
from uuid import uuid4

from agentic_harness.shared.contracts import EvidenceEnvelope, SafeReference, TelemetrySink


@runtime_checkable
class PromptLifecycleHook(Protocol):
    """Receive bounded lifecycle facts without prompt or identity payloads."""

    def lifecycle(
        self,
        event_type: str,
        *,
        name: str,
        version: str,
        outcome: str,
        source_kind: str,
        cache_hit: bool = False,
        fallback_used: bool = False,
        section_count: int = 0,
        reason_code: str | None = None,
        references: tuple[SafeReference, ...] = (),
    ) -> EvidenceEnvelope | None:
        """Record one content-free prompt lifecycle event."""

        ...


class PromptLifecycleEvidence:
    """Contracts adapter for a host-provided telemetry sink."""

    def __init__(
        self,
        sink: TelemetrySink | None = None,
        *,
        producer: str = "agentic.prompts",
    ) -> None:
        self._sink = sink
        self._producer = producer

    def lifecycle(
        self,
        event_type: str,
        *,
        name: str,
        version: str,
        outcome: str,
        source_kind: str,
        cache_hit: bool = False,
        fallback_used: bool = False,
        section_count: int = 0,
        reason_code: str | None = None,
        references: tuple[SafeReference, ...] = (),
    ) -> EvidenceEnvelope:
        """Build and best-effort publish payload-free lifecycle evidence."""

        attributes: dict[str, str | bool | int | None] = {
            "name": name,
            "version": version,
            "outcome": outcome,
            "source_kind": source_kind,
            "cache_hit": cache_hit,
            "fallback_used": fallback_used,
            "section_count": section_count,
            "reason_code": reason_code,
        }
        envelope = EvidenceEnvelope.from_mapping(
            event_id=f"prompt-{uuid4().hex}",
            event_type=event_type,
            producer=self._producer,
            attributes=attributes,
            references=references,
        )
        if self._sink is not None:
            try:
                self._sink.event(envelope)
            except Exception:  # noqa: BLE001 - evidence must not alter prompt behavior.
                pass
        return envelope


def emit_lifecycle(
    hook: PromptLifecycleHook | None,
    event_type: str,
    **fields: object,
) -> None:
    """Invoke an optional lifecycle hook without affecting prompt behavior."""

    if hook is None:
        return
    try:
        hook.lifecycle(event_type, **fields)  # type: ignore[arg-type]
    except Exception:  # noqa: BLE001 - evidence hooks are always fail-open.
        return


def source_kind(source: str) -> str:
    """Return a bounded backend classification without exposing a location."""

    if source.startswith("s3://"):
        return "s3"
    if source.startswith("local:"):
        return "local"
    if source.startswith("memory:"):
        return "memory"
    if source == "composed":
        return "composed"
    if source.startswith("agentcore-config-bundle"):
        return "agentcore-config-bundle"
    return "external"


__all__ = [
    "PromptLifecycleEvidence",
    "PromptLifecycleHook",
    "emit_lifecycle",
    "source_kind",
]
