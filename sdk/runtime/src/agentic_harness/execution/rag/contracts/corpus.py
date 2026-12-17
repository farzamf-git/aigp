"""Immutable corpus, revision, and activation contracts for provider-neutral RAG."""

from __future__ import annotations

from datetime import datetime
from enum import StrEnum

from pydantic import Field, model_validator

from agentic_harness.shared.contracts import ImmutableSchema


class CorpusClassification(StrEnum):
    """Portable information-classification bands."""

    PUBLIC = "public"
    INTERNAL = "internal"
    CONFIDENTIAL = "confidential"
    RESTRICTED = "restricted"


class TenancyProfile(StrEnum):
    """Isolation shape required by a corpus."""

    SHARED_PUBLIC = "shared_public"
    SHARED_INTERNAL = "shared_internal"
    METADATA_PARTITIONED = "metadata_partitioned"
    DEDICATED_CORPUS = "dedicated_corpus"
    DEDICATED_PROVIDER = "dedicated_provider"
    DEDICATED_ACCOUNT = "dedicated_account"


class RetrievalStrategy(StrEnum):
    """Provider-neutral retrieval strategies."""

    RETRIEVE = "retrieve"
    RETRIEVE_RERANK = "retrieve_rerank"
    AGENTIC = "agentic"


class RevisionStatus(StrEnum):
    """Governed lifecycle state of an immutable corpus revision."""

    DRAFT = "draft"
    CLASSIFYING = "classifying"
    QUARANTINED = "quarantined"
    VALIDATED = "validated"
    INGESTING = "ingesting"
    VERIFYING = "verifying"
    READY = "ready"
    ACTIVE = "active"
    DEPRECATED = "deprecated"
    TOMBSTONED = "tombstoned"


class CorpusRef(ImmutableSchema):
    """Stable logical corpus identity."""

    alias: str = Field(min_length=1, max_length=128, pattern=r"^[a-z0-9][a-z0-9._-]*$")


class RetrievalExecutionRequirements(ImmutableSchema):
    """Execution features a corpus asks the selected provider to supply."""

    streaming: bool = False
    provider_generation: bool = False


class CorpusDefinition(ImmutableSchema):
    """Application-neutral policy and capability requirements for one corpus."""

    ref: CorpusRef
    owner_ref: str = Field(min_length=1, max_length=256)
    classification: CorpusClassification
    tenancy_profile: TenancyProfile
    allowed_purposes: tuple[str, ...] = Field(min_length=1)
    required_capabilities: frozenset[str] = frozenset()
    required_filter_keys: frozenset[str] = frozenset()
    default_strategy: RetrievalStrategy = RetrievalStrategy.RETRIEVE
    max_results: int = Field(default=10, ge=1, le=100)
    minimum_score: float | None = Field(default=None, ge=0.0, le=1.0)
    content_cache_allowed: bool = False
    execution: RetrievalExecutionRequirements = Field(
        default_factory=RetrievalExecutionRequirements
    )

    @model_validator(mode="after")
    def validate_isolation_contract(self) -> CorpusDefinition:
        if (
            self.tenancy_profile is TenancyProfile.METADATA_PARTITIONED
            and not self.required_filter_keys
        ):
            raise ValueError("metadata-partitioned corpora require trusted filter keys")
        if len(set(self.allowed_purposes)) != len(self.allowed_purposes):
            raise ValueError("allowed purposes must be unique")
        return self


class CorpusRevision(ImmutableSchema):
    """Immutable source and provider snapshot for one corpus revision."""

    corpus: CorpusRef
    revision_id: str = Field(min_length=1, max_length=128)
    manifest_digest: str = Field(min_length=16, max_length=128)
    provider_target_ref: str = Field(min_length=1, max_length=512)
    provider_capability_snapshot: frozenset[str] = frozenset()
    metadata_schema_version: str = Field(min_length=1, max_length=64)
    acl_schema_version: str = Field(min_length=1, max_length=64)
    source_revision_refs: tuple[str, ...] = ()
    residency_regions: tuple[str, ...] = ()
    status: RevisionStatus
    created_at: datetime
    activated_at: datetime | None = None
    previous_revision_id: str | None = None
    rollback_revision_id: str | None = None

    @model_validator(mode="after")
    def validate_activation(self) -> CorpusRevision:
        if self.status is RevisionStatus.ACTIVE and self.activated_at is None:
            raise ValueError("active revisions require activated_at")
        if self.activated_at is not None and self.activated_at < self.created_at:
            raise ValueError("activated_at cannot precede created_at")
        return self


class CorpusState(ImmutableSchema):
    """Resolved corpus definition and its current active revision."""

    definition: CorpusDefinition
    active_revision: CorpusRevision

    @model_validator(mode="after")
    def validate_active_revision(self) -> CorpusState:
        if self.definition.ref != self.active_revision.corpus:
            raise ValueError("corpus definition and active revision must match")
        if self.active_revision.status is not RevisionStatus.ACTIVE:
            raise ValueError("resolved corpus revision must be active")
        return self


__all__ = [
    "CorpusClassification",
    "CorpusDefinition",
    "CorpusRef",
    "CorpusRevision",
    "CorpusState",
    "RetrievalExecutionRequirements",
    "RetrievalStrategy",
    "RevisionStatus",
    "TenancyProfile",
]
