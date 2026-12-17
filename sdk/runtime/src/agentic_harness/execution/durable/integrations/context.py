"""Context-source adapter owned by Durable Execution."""

from __future__ import annotations

import hashlib
from typing import Any

from agentic_harness.execution.durable.contracts import StepCheckpoint
from agentic_harness.shared.context import (
    ContextFragment,
    ContextSourceKind,
    ContextSourceRef,
    ContextTrustLevel,
    InstructionAuthority,
)
from agentic_harness.shared.contracts import SafeReference


def durable_state_to_context_fragment(
    checkpoint: StepCheckpoint,
    state: Any,
    *,
    slot: str = "state",
    source_id: str = "durable-checkpoint",
    source_reference: SafeReference | None = None,
    content_reference: SafeReference | None = None,
    sensitivity: frozenset[str] = frozenset(),
) -> ContextFragment:
    """Adapt state rehydrated through a verified checkpoint.

    The caller remains responsible for loading ``state`` through the Durable
    persistence port and verifying its digest. Raw checkpoint output references
    are not copied into model-visible content or telemetry.
    """

    identity = ":".join(
        (
            checkpoint.execution_id,
            checkpoint.step_id,
            str(checkpoint.attempt),
            checkpoint.input_digest,
        )
    )
    fragment_id = hashlib.sha256(identity.encode("utf-8")).hexdigest()[:24]
    return ContextFragment(
        fragment_id=f"durable-{fragment_id}",
        source=ContextSourceRef(
            source_id=source_id,
            kind=ContextSourceKind.DURABLE,
            version=checkpoint.plan_version,
            reference=source_reference,
        ),
        slot=slot,
        content=state,
        trust=ContextTrustLevel.SYSTEM,
        instruction_authority=InstructionAuthority.DATA,
        sensitivity=sensitivity,
        priority=90,
        occurred_at=checkpoint.completed_at,
        content_reference=content_reference,
        metadata={
            "attempt": checkpoint.attempt,
            "source": checkpoint.source,
            "step_id": checkpoint.step_id,
        },
    )


__all__ = ["durable_state_to_context_fragment"]
