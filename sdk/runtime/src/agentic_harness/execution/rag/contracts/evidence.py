"""Privacy-safe evidence, transient content, citation, and abstention contracts."""

from __future__ import annotations

from enum import StrEnum

from pydantic import Field, model_validator

from agentic_harness.execution.rag.contracts.corpus import RetrievalStrategy
from agentic_harness.shared.contracts import ImmutableSchema


class ContentPartKind(StrEnum):
    """Supported Release-1 content part kinds."""

    TEXT = "text"
    TABLE = "table"
    TRANSCRIPT = "transcript"


class RetrievedContentPart(ImmutableSchema):
    """One transient content part excluded from default serialization and repr."""

    kind: ContentPartKind
    text: str = Field(min_length=1, max_length=100_000, exclude=True, repr=False)


class RetrievedContent(ImmutableSchema):
    """Bounded transient content that must not enter durable evidence."""

    parts: tuple[RetrievedContentPart, ...] = Field(
        min_length=1,
        max_length=32,
        exclude=True,
        repr=False,
    )
    media_type: str = Field(min_length=1, max_length=128)
    classification: str = Field(min_length=1, max_length=64)
    locale: str = Field(default="und", min_length=2, max_length=35)
    ephemeral_source_handle: str = Field(
        min_length=1,
        max_length=512,
        exclude=True,
        repr=False,
    )

    @property
    def character_count(self) -> int:
        """Return the transient payload size without exposing its content."""

        return sum(len(part.text) for part in self.parts)


class RetrievedEvidence(ImmutableSchema):
    """Content-free durable evidence for one released retrieval item."""

    evidence_ref: str = Field(min_length=1, max_length=256)
    corpus_alias: str
    revision_id: str
    source_ref: str
    source_revision_ref: str
    chunk_ref: str
    rank: int = Field(ge=1)
    provider_score: float | None = None
    rerank_score: float | None = None
    reranking_applied: bool = False
    filter_digest: str = Field(min_length=16, max_length=128)
    policy_decision_ref: str = Field(min_length=1, max_length=256)
    authority_ref: str = Field(min_length=1, max_length=256)
    authority_version: int = Field(ge=1)
    strategy: RetrievalStrategy
    provider_target_ref: str = Field(min_length=1, max_length=512)


class Citation(ImmutableSchema):
    """Safe citation metadata bound to a released evidence item."""

    citation_ref: str = Field(min_length=1, max_length=256)
    evidence_ref: str = Field(min_length=1, max_length=256)
    corpus_alias: str
    revision_id: str
    source_ref: str
    source_revision_ref: str
    chunk_ref: str
    display_label: str = Field(min_length=1, max_length=256)
    page: int | None = Field(default=None, ge=1)
    section: str | None = Field(default=None, max_length=256)
    verified: bool = True


class EvidenceItem(ImmutableSchema):
    """Transient content paired with independently serializable safe evidence."""

    content: RetrievedContent = Field(repr=False)
    evidence: RetrievedEvidence
    citation: Citation


class AbstentionCode(StrEnum):
    """Stable reasons for returning no evidence."""

    NO_RESULTS = "no_results"
    INSUFFICIENT_RELEVANCE = "insufficient_relevance"
    UNSAFE_RESULTS = "unsafe_results"


class Abstention(ImmutableSchema):
    """Explicit governed no-answer outcome."""

    code: AbstentionCode
    reason: str = Field(min_length=1, max_length=256)


class EvidenceSet(ImmutableSchema):
    """Authorized, validated evidence returned by ``knowledge.retrieve``."""

    corpus_alias: str
    revision_id: str
    strategy: RetrievalStrategy
    policy_decision_ref: str
    authority_ref: str
    authority_version: int = Field(ge=1)
    filter_digest: str
    items: tuple[EvidenceItem, ...] = ()
    abstention: Abstention | None = None
    cache_hit: bool = False

    @model_validator(mode="after")
    def validate_outcome(self) -> EvidenceSet:
        if bool(self.items) == (self.abstention is not None):
            raise ValueError("evidence set requires either items or one abstention")
        return self


class RAGToolResult(ImmutableSchema):
    """Canonical output of the provider-neutral knowledge tool."""

    operation: str = "knowledge.retrieve@v1"
    evidence_set: EvidenceSet


class DocumentContentResult(ImmutableSchema):
    """Freshly authorized bounded source content."""

    corpus_alias: str
    revision_id: str
    source_ref: str
    source_revision_ref: str
    policy_decision_ref: str
    authority_ref: str
    authority_version: int = Field(ge=1)
    content: RetrievedContent = Field(repr=False)


__all__ = [
    "Abstention",
    "AbstentionCode",
    "Citation",
    "ContentPartKind",
    "DocumentContentResult",
    "EvidenceItem",
    "EvidenceSet",
    "RAGToolResult",
    "RetrievedContent",
    "RetrievedContentPart",
    "RetrievedEvidence",
]
