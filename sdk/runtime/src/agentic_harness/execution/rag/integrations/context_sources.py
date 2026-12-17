"""Expose released RAG evidence through the generic Context source port."""

from __future__ import annotations

from collections.abc import Callable

from agentic_harness.execution.rag.contracts import EvidenceSet
from agentic_harness.shared.context.sources import (
    ContextAbstentionCode,
    ContextCitation,
    ContextProviderKind,
    ContextSourceAbstention,
    ContextSourceBatch,
    ContextSourceDefinition,
    ContextSourceItem,
    ContextSourceQuery,
    TrustedContextScope,
)

type RAGEvidenceRetriever = Callable[
    [ContextSourceDefinition, ContextSourceQuery, TrustedContextScope],
    EvidenceSet,
]
type RAGAuthorityMatcher = Callable[[EvidenceSet, TrustedContextScope], bool]


class RAGContextQuerySource:
    """Bridge the RAG-owned evidence release into generic source acquisition."""

    def __init__(
        self,
        retrieve: RAGEvidenceRetriever,
        *,
        authority_matcher: RAGAuthorityMatcher | None = None,
    ) -> None:
        self._retrieve = retrieve
        self._authority_matcher = authority_matcher or _opaque_authority_matches

    def query(
        self,
        definition: ContextSourceDefinition,
        request: ContextSourceQuery,
        scope: TrustedContextScope,
        *,
        policy_decision_ref: str,
    ) -> ContextSourceBatch:
        if definition.provider is not ContextProviderKind.RAG_BRIDGE:
            raise ValueError("RAG context adapter requires provider=rag_bridge")
        evidence_set = self._retrieve(definition, request, scope)
        if not self._authority_matcher(evidence_set, scope):
            raise PermissionError("RAG evidence authority does not match context scope")
        if evidence_set.abstention is not None:
            return ContextSourceBatch(
                query_id=request.query_id,
                source_id=definition.source_id,
                source_version=definition.version,
                provider=definition.provider,
                policy_decision_ref=policy_decision_ref,
                authority_ref=scope.authority_ref,
                authority_version=scope.authority_version,
                abstention=ContextSourceAbstention(
                    code=ContextAbstentionCode(evidence_set.abstention.code.value),
                    reason=evidence_set.abstention.reason,
                ),
                cache_hit=evidence_set.cache_hit,
            )
        items = tuple(
            ContextSourceItem(
                item_ref=item.evidence.evidence_ref,
                text="\n".join(part.text for part in item.content.parts),
                citation=ContextCitation(
                    citation_ref=item.citation.citation_ref,
                    source_ref=item.citation.source_ref,
                    display_label=item.citation.display_label,
                    source_revision_ref=item.citation.source_revision_ref,
                    page=item.citation.page,
                    section=item.citation.section,
                    verified=item.citation.verified,
                ),
                sensitivity=frozenset({item.content.classification}),
                confidence=item.evidence.rerank_score or item.evidence.provider_score,
                metadata={
                    "rank": item.evidence.rank,
                    "strategy": item.evidence.strategy.value,
                    "reranking_applied": item.evidence.reranking_applied,
                },
            )
            for item in evidence_set.items
        )
        return ContextSourceBatch(
            query_id=request.query_id,
            source_id=definition.source_id,
            source_version=definition.version,
            provider=definition.provider,
            policy_decision_ref=policy_decision_ref,
            authority_ref=scope.authority_ref,
            authority_version=scope.authority_version,
            items=items,
            cache_hit=evidence_set.cache_hit,
        )


def _opaque_authority_matches(
    evidence_set: EvidenceSet,
    scope: TrustedContextScope,
) -> bool:
    """Default to exact opaque-reference and revision matching."""

    return (
        evidence_set.authority_ref == scope.authority_ref.value
        and evidence_set.authority_version == scope.authority_version
    )


__all__ = [
    "RAGAuthorityMatcher",
    "RAGContextQuerySource",
    "RAGEvidenceRetriever",
]
