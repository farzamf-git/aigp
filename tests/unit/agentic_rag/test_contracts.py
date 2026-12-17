"""Immutable contracts keep caller intent, trusted scope, and content separate."""

from __future__ import annotations

from datetime import timedelta

import pytest
from pydantic import ValidationError

from agentic_harness.execution.rag import (
    CorpusDefinition,
    RAGToolRequest,
    RetrievalExecutionRequirements,
    RetrievalStrategy,
    RetrievedContent,
    RetrievedContentPart,
    TrustedRetrievalScope,
)

from .conftest import NOW, make_scope, make_state


def test_tool_request_rejects_trusted_fields_and_is_immutable() -> None:
    with pytest.raises(ValidationError, match="tenant_id"):
        RAGToolRequest(
            query="policy",
            requested_corpus_alias="policy",
            requested_purpose="support",
            tenant_id="tenant-a",
        )

    request = RAGToolRequest(
        query="policy",
        requested_corpus_alias="policy",
        requested_purpose="support",
    )
    with pytest.raises(ValidationError):
        request.query = "changed"


def test_trusted_scope_requires_effective_corpus_to_be_permitted() -> None:
    payload = make_scope().model_dump()
    payload["permitted_corpora"] = ("other",)
    with pytest.raises(ValidationError, match="effective corpus"):
        TrustedRetrievalScope.model_validate(payload)


def test_expired_scope_remains_structurally_valid_for_governance_to_reject() -> None:
    scope = make_scope(expires_at=NOW - timedelta(seconds=1))
    assert scope.expires_at < NOW


def test_transient_content_is_absent_from_default_serialization_and_repr() -> None:
    content = RetrievedContent(
        parts=(RetrievedContentPart(kind="text", text="private content"),),
        media_type="text/plain",
        classification="internal",
        ephemeral_source_handle="source:private",
    )

    assert "private content" not in repr(content)
    assert "source:private" not in repr(content)
    serialized = content.model_dump()
    assert "parts" not in serialized
    assert "ephemeral_source_handle" not in serialized
    assert "private content" not in str(serialized)


def test_metadata_partitioned_corpus_requires_trusted_filter_keys() -> None:
    state = make_state()
    payload = state.definition.model_dump()
    payload["required_filter_keys"] = ()
    with pytest.raises(ValidationError, match="trusted filter keys"):
        CorpusDefinition.model_validate(payload)


def test_contract_can_represent_but_not_enable_future_execution_modes() -> None:
    state = make_state()
    future = state.definition.model_copy(
        update={
            "default_strategy": RetrievalStrategy.AGENTIC,
            "execution": RetrievalExecutionRequirements(
                streaming=True,
                provider_generation=True,
            ),
        }
    )
    assert future.execution.streaming is True
    assert future.execution.provider_generation is True
