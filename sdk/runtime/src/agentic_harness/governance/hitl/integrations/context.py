"""Context-source adapters owned by the HITL capability."""

from __future__ import annotations

import hashlib
from typing import Any

from agentic_harness.governance.hitl.contracts import ReviewTask
from agentic_harness.shared.context import (
    ContextFragment,
    ContextSourceKind,
    ContextSourceRef,
    ContextTrustLevel,
    InstructionAuthority,
)
from agentic_harness.shared.contracts import SafeReference


def review_state_to_context_fragment(
    task: ReviewTask,
    *,
    slot: str = "review",
    source_id: str = "hitl-review",
    source_reference: SafeReference | None = None,
) -> ContextFragment:
    """Expose only bounded review state, never the referenced business payload."""

    fragment_id = hashlib.sha256(task.review_id.encode("utf-8")).hexdigest()[:24]
    return ContextFragment(
        fragment_id=f"hitl-{fragment_id}",
        source=ContextSourceRef(
            source_id=source_id,
            kind=ContextSourceKind.HITL,
            version=f"v{task.version}",
            reference=source_reference,
        ),
        slot=slot,
        content={
            "category": task.category,
            "state": task.state.value,
            "priority": task.priority,
            "required_approvals": task.required_approvals,
            "approval_votes": task.approval_votes,
            "denial_votes": task.denial_votes,
            "cycle": task.cycle,
        },
        trust=ContextTrustLevel.SYSTEM,
        instruction_authority=InstructionAuthority.DATA,
        priority=task.priority,
        occurred_at=task.updated_at,
        metadata={"source": task.source.value},
    )


def authorized_review_payload_to_context_fragment(
    task: ReviewTask,
    payload: Any,
    *,
    slot: str = "review_payload",
    content_reference: SafeReference | None = None,
    sensitivity: frozenset[str] = frozenset(),
) -> ContextFragment:
    """Adapt a payload only after HITL authorization and version verification."""

    identity = f"{task.review_id}:{task.payload_version or 0}:{task.cycle}"
    fragment_id = hashlib.sha256(identity.encode("utf-8")).hexdigest()[:24]
    return ContextFragment(
        fragment_id=f"hitl-payload-{fragment_id}",
        source=ContextSourceRef(
            source_id="hitl-authorized-payload",
            kind=ContextSourceKind.HITL,
            version=f"v{task.payload_version or 0}",
        ),
        slot=slot,
        content=payload,
        trust=ContextTrustLevel.AUTHENTICATED,
        instruction_authority=InstructionAuthority.DATA,
        sensitivity=sensitivity,
        priority=task.priority,
        occurred_at=task.updated_at,
        content_reference=content_reference,
        metadata={"cycle": task.cycle},
    )


__all__ = [
    "authorized_review_payload_to_context_fragment",
    "review_state_to_context_fragment",
]
