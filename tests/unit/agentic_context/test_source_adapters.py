"""Source-owned adapters into the reusable Context Compiler."""

from __future__ import annotations

from datetime import UTC, datetime

from agentic_harness.control_plane.registry import RegistryRecord, RegistryRecordKind
from agentic_harness.control_plane.registry.integrations import (
    registry_records_to_context_fragments,
)
from agentic_harness.execution.durable import StepCheckpoint
from agentic_harness.execution.durable.integrations import durable_state_to_context_fragment
from agentic_harness.execution.memory import MemoryRecord
from agentic_harness.execution.memory.integrations import (
    memory_records_to_context_fragments,
)
from agentic_harness.governance.hitl import ReviewSource, ReviewTask
from agentic_harness.governance.hitl.integrations import (
    authorized_review_payload_to_context_fragment,
    review_state_to_context_fragment,
)
from agentic_harness.shared.context import ContextSourceKind, ContextTrustLevel

NOW = datetime(2026, 10, 6, tzinfo=UTC)


def test_memory_adapter_preserves_content_but_opaques_provider_record_id() -> None:
    record = MemoryRecord(
        record_id="provider-record-sensitive-123",
        content="Borrower prefers a fixed-rate product.",
        strategy_id="preference",
        namespaces=("tenant/t-1/actor/a-1",),
        created_at=NOW,
        score=0.82,
    )

    (fragment,) = memory_records_to_context_fragments((record,))

    assert fragment.source.kind is ContextSourceKind.MEMORY
    assert fragment.trust is ContextTrustLevel.AUTHENTICATED
    assert fragment.content == record.content
    assert record.record_id not in fragment.fragment_id
    assert fragment.priority == 82


def test_durable_adapter_requires_caller_rehydrated_state_and_hides_execution_id() -> None:
    checkpoint = StepCheckpoint(
        execution_id="execution-sensitive-123",
        step_id="eligibility",
        attempt=2,
        plan_version="v3",
        input_digest="a" * 64,
        target_ref="Agent:eligibility",
        completed_at=NOW,
        output_ref="opaque/output/ref",
        output_digest="b" * 64,
    )

    fragment = durable_state_to_context_fragment(
        checkpoint,
        {"decision": "APPROVED"},
    )

    assert fragment.source.kind is ContextSourceKind.DURABLE
    assert fragment.trust is ContextTrustLevel.SYSTEM
    assert fragment.content == {"decision": "APPROVED"}
    assert checkpoint.execution_id not in fragment.fragment_id
    assert checkpoint.output_ref not in str(fragment.content)


def test_registry_adapter_excludes_provider_ref_and_arbitrary_attributes() -> None:
    record = RegistryRecord(
        kind=RegistryRecordKind.AGENT,
        name="eligibility",
        version="v2",
        ref="arn:aws:bedrock-agentcore:region:account:runtime/sensitive",
        description="Evaluates consumer eligibility.",
        agentcore_backed=True,
        attributes={"secretish": "must-not-cross"},
    )

    (fragment,) = registry_records_to_context_fragments((record,))

    assert fragment.source.kind is ContextSourceKind.REGISTRY
    assert fragment.content == {
        "kind": "agent",
        "name": "eligibility",
        "version": "v2",
        "description": "Evaluates consumer eligibility.",
        "agentcore_backed": True,
    }
    assert record.ref not in str(fragment.content)
    assert "secretish" not in str(fragment.content)


def test_hitl_state_adapter_never_dereferences_business_payload() -> None:
    task = ReviewTask(
        review_id="review-sensitive-123",
        tenant_id="tenant-sensitive-123",
        subject_ref="subject-sensitive-123",
        source=ReviewSource.ASSESSMENT,
        category="consumer-exception",
        payload_ref="s3://private-bucket/highly-sensitive-payload.json",
        payload_version=4,
        priority=80,
    )

    state = review_state_to_context_fragment(task)
    payload = authorized_review_payload_to_context_fragment(
        task,
        {"decision": "ESCALATED"},
    )

    assert state.source.kind is ContextSourceKind.HITL
    assert task.payload_ref not in str(state.content)
    assert task.tenant_id not in str(state.content)
    assert task.review_id not in state.fragment_id
    assert payload.content == {"decision": "ESCALATED"}
    assert payload.trust is ContextTrustLevel.AUTHENTICATED
