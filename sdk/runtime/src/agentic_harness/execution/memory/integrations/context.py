"""Context-source adapter owned by the Memory capability."""

from __future__ import annotations

import hashlib
from collections.abc import Iterable

from agentic_harness.execution.memory.contracts import MemoryRecord
from agentic_harness.shared.context import (
    ContextFragment,
    ContextSourceKind,
    ContextSourceRef,
    ContextTrustLevel,
    InstructionAuthority,
)
from agentic_harness.shared.contracts import SafeReference


def memory_records_to_context_fragments(
    records: Iterable[MemoryRecord],
    *,
    slot: str = "memory",
    source_id: str = "memory-retrieval",
    provider: str | None = None,
    source_reference: SafeReference | None = None,
    trust: ContextTrustLevel = ContextTrustLevel.AUTHENTICATED,
    sensitivity: frozenset[str] = frozenset(),
) -> tuple[ContextFragment, ...]:
    """Project already-authorized memory records into compiler fragments.

    Retrieval, tenant isolation, authorization, and revision selection remain
    Memory responsibilities. Context Compilation performs the destination
    authorization and minimization again before prompt assembly or delegation.
    """

    fragments: list[ContextFragment] = []
    for record in records:
        opaque_record_id = hashlib.sha256(record.record_id.encode("utf-8")).hexdigest()[:24]
        fragments.append(
            ContextFragment(
                fragment_id=f"memory-{opaque_record_id}",
                source=ContextSourceRef(
                    source_id=source_id,
                    kind=ContextSourceKind.MEMORY,
                    provider=provider,
                    reference=source_reference,
                ),
                slot=slot,
                content=record.content,
                trust=trust,
                instruction_authority=InstructionAuthority.DATA,
                sensitivity=sensitivity,
                priority=_priority(record.score),
                occurred_at=record.created_at,
                metadata={
                    "strategy_id": record.strategy_id,
                    **({"score": record.score} if record.score is not None else {}),
                },
            )
        )
    return tuple(fragments)


def _priority(score: float | None) -> int:
    if score is None:
        return 50
    return max(0, min(100, round(score * 100)))


__all__ = ["memory_records_to_context_fragments"]
