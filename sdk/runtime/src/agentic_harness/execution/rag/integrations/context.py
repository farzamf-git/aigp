"""Context and Prompt capability adapters for released RAG evidence."""

from __future__ import annotations

import hashlib
from dataclasses import dataclass

from agentic_harness.execution.rag.contracts import EvidenceSet
from agentic_harness.shared.context import (
    CompiledContextView,
    ContextCompilationPlan,
    ContextCompiler,
    ContextFragment,
    ContextSourceKind,
    ContextSourceRef,
    ContextTrustLevel,
    InstructionAuthority,
)
from agentic_harness.shared.contracts import SafeReference


@dataclass(frozen=True, slots=True)
class RAGContextLimits:
    """Deterministic bounds applied before evidence reaches prompt assembly."""

    max_items: int = 8
    max_item_characters: int = 8_000
    max_total_characters: int = 24_000

    def __post_init__(self) -> None:
        if min(self.max_items, self.max_item_characters, self.max_total_characters) < 1:
            raise ValueError("RAG context limits must be positive")


def evidence_set_to_context_fragments(
    evidence_set: EvidenceSet,
    *,
    limits: RAGContextLimits | None = None,
    slot: str = "knowledge",
    source_id: str = "rag-retrieval",
    provider: str | None = None,
    source_reference: SafeReference | None = None,
    sensitivity: frozenset[str] = frozenset(),
    priority: int = 70,
) -> tuple[ContextFragment, ...]:
    """Project only released evidence into bounded compiler fragments.

    Transient text remains in the returned in-memory ``ContextFragment`` and is
    never persisted by this adapter. Citation metadata travels beside the text
    so the Context and Prompt capabilities can retain source attribution.
    """

    resolved_limits = limits or RAGContextLimits()
    fragments: list[ContextFragment] = []
    total_characters = 0
    for item in evidence_set.items[: resolved_limits.max_items]:
        text = "\n".join(part.text for part in item.content.parts)
        truncated = len(text) > resolved_limits.max_item_characters
        text = text[: resolved_limits.max_item_characters]
        remaining = resolved_limits.max_total_characters - total_characters
        if remaining <= 0:
            break
        if len(text) > remaining:
            text = text[:remaining]
            truncated = True
        if not text:
            break
        total_characters += len(text)
        citation = item.citation
        evidence = item.evidence
        fragments.append(
            ContextFragment(
                fragment_id=f"rag-{_fragment_digest(evidence.evidence_ref)}",
                source=ContextSourceRef(
                    source_id=source_id,
                    kind=ContextSourceKind.TOOL,
                    version=evidence_set.revision_id,
                    provider=provider,
                    reference=source_reference,
                ),
                slot=slot,
                content={
                    "text": text,
                    "citation": {
                        "citation_ref": citation.citation_ref,
                        "evidence_ref": citation.evidence_ref,
                        "display_label": citation.display_label,
                        "source_ref": citation.source_ref,
                        "source_revision_ref": citation.source_revision_ref,
                        "chunk_ref": citation.chunk_ref,
                        "page": citation.page,
                        "section": citation.section,
                        "verified": citation.verified,
                    },
                },
                trust=ContextTrustLevel.AUTHENTICATED,
                instruction_authority=InstructionAuthority.DATA,
                sensitivity=sensitivity,
                priority=priority,
                metadata={
                    "rank": evidence.rank,
                    "strategy": evidence.strategy.value,
                    "truncated": truncated,
                    "reranking_applied": evidence.reranking_applied,
                },
            )
        )
    return tuple(fragments)


def compile_evidence_context(
    evidence_set: EvidenceSet,
    *,
    compiler: ContextCompiler,
    plan: ContextCompilationPlan,
    limits: RAGContextLimits | None = None,
    slot: str = "knowledge",
    provider: str | None = None,
    source_reference: SafeReference | None = None,
    sensitivity: frozenset[str] = frozenset(),
) -> CompiledContextView:
    """Compile released evidence into the structural view consumed by Prompts."""

    return compiler.compile(
        plan,
        evidence_set_to_context_fragments(
            evidence_set,
            limits=limits,
            slot=slot,
            provider=provider,
            source_reference=source_reference,
            sensitivity=sensitivity,
        ),
    )


def _fragment_digest(value: str) -> str:
    return hashlib.sha256(value.encode("utf-8")).hexdigest()[:24]


__all__ = [
    "RAGContextLimits",
    "compile_evidence_context",
    "evidence_set_to_context_fragments",
]
