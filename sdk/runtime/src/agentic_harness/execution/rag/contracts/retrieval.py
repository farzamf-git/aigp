"""Provider-neutral retrieval request and normalized response contracts."""

from __future__ import annotations

from typing import Any

from pydantic import Field

from agentic_harness.execution.rag.contracts.corpus import RetrievalStrategy
from agentic_harness.execution.rag.contracts.scope import TrustedFilter
from agentic_harness.shared.contracts import ImmutableSchema


class ProviderRetrievalRequest(ImmutableSchema):
    """Effective request sent to a selected provider adapter."""

    query: str = Field(min_length=1, max_length=4_000, repr=False)
    corpus_alias: str = Field(min_length=1, max_length=128)
    revision_id: str = Field(min_length=1, max_length=128)
    strategy: RetrievalStrategy
    max_results: int = Field(ge=1, le=100)
    mandatory_filters: tuple[TrustedFilter, ...] = ()


class ProviderRetrievedItem(ImmutableSchema):
    """One normalized provider candidate before governance and release."""

    source_ref: str = Field(min_length=1, max_length=512)
    source_revision_ref: str = Field(min_length=1, max_length=256)
    chunk_ref: str = Field(min_length=1, max_length=256)
    content_text: str = Field(min_length=1, max_length=200_000, repr=False)
    metadata: dict[str, Any] = Field(default_factory=dict, repr=False)
    score: float = Field(ge=0.0, le=1.0)
    provider_score: float | None = None
    rerank_score: float | None = None
    reranking_applied: bool = False
    locale: str = Field(default="und", min_length=2, max_length=35)
    media_type: str = Field(default="text/plain", min_length=1, max_length=128)
    page: int | None = Field(default=None, ge=1)
    section: str | None = Field(default=None, max_length=256)
    display_label: str | None = Field(default=None, max_length=256)


class ProviderRetrievalResult(ImmutableSchema):
    """Normalized provider result that still requires governance validation."""

    provider_target_ref: str = Field(min_length=1, max_length=512)
    corpus_alias: str = Field(min_length=1, max_length=128)
    revision_id: str = Field(min_length=1, max_length=128)
    items: tuple[ProviderRetrievedItem, ...] = ()
    provider_request_ref: str | None = Field(default=None, min_length=1, max_length=256)


class ProviderDocumentRequest(ImmutableSchema):
    """Effective bounded request for source content."""

    corpus_alias: str
    revision_id: str
    source_ref: str
    max_characters: int = Field(ge=1, le=100_000)
    mandatory_filters: tuple[TrustedFilter, ...] = ()


class ProviderDocumentResult(ImmutableSchema):
    """Normalized source content returned after fresh authorization."""

    provider_target_ref: str
    corpus_alias: str
    revision_id: str
    source_ref: str
    source_revision_ref: str
    content_text: str = Field(min_length=1, max_length=100_000, repr=False)
    metadata: dict[str, Any] = Field(default_factory=dict, repr=False)
    media_type: str = Field(default="text/plain", min_length=1, max_length=128)
    locale: str = Field(default="und", min_length=2, max_length=35)


__all__ = [
    "ProviderDocumentRequest",
    "ProviderDocumentResult",
    "ProviderRetrievalRequest",
    "ProviderRetrievalResult",
    "ProviderRetrievedItem",
]
