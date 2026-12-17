"""Immutable ingestion and source-manifest contracts."""

from __future__ import annotations

from datetime import datetime
from enum import StrEnum

from pydantic import Field, model_validator

from agentic_harness.execution.rag.contracts.corpus import CorpusRef
from agentic_harness.shared.contracts import ImmutableSchema


class IngestionStatus(StrEnum):
    """Normalized provider ingestion states."""

    QUEUED = "queued"
    RUNNING = "running"
    COMPLETE = "complete"
    FAILED = "failed"
    CANCELLED = "cancelled"


class SourceObjectRef(ImmutableSchema):
    """Immutable identity and provenance for one approved source object."""

    source_ref: str = Field(min_length=1, max_length=512)
    version_ref: str = Field(min_length=1, max_length=256)
    checksum: str = Field(min_length=16, max_length=128)
    media_type: str = Field(min_length=1, max_length=128)
    classification: str = Field(min_length=1, max_length=64)
    acquired_at: datetime


class SourceManifest(ImmutableSchema):
    """Approved immutable input to an ingestion revision."""

    digest: str = Field(min_length=16, max_length=128)
    sources: tuple[SourceObjectRef, ...] = Field(min_length=1)
    created_at: datetime


class IngestionRequest(ImmutableSchema):
    """Provider-neutral request to ingest one immutable source manifest."""

    corpus: CorpusRef
    revision_id: str = Field(min_length=1, max_length=128)
    manifest: SourceManifest
    idempotency_key: str = Field(min_length=8, max_length=256)


class IngestionRunRef(ImmutableSchema):
    """Stable provider-neutral ingestion-run identity."""

    run_ref: str = Field(min_length=1, max_length=256)


class IngestionRun(ImmutableSchema):
    """Normalized ingestion status and reconciliation counts."""

    ref: IngestionRunRef
    corpus: CorpusRef
    revision_id: str
    status: IngestionStatus
    submitted_at: datetime
    completed_at: datetime | None = None
    expected_sources: int = Field(ge=0)
    processed_sources: int = Field(default=0, ge=0)
    failed_sources: int = Field(default=0, ge=0)
    failure_code: str | None = None

    @model_validator(mode="after")
    def validate_reconciliation(self) -> IngestionRun:
        if self.processed_sources + self.failed_sources > self.expected_sources:
            raise ValueError("processed and failed sources cannot exceed expected sources")
        terminal = {
            IngestionStatus.COMPLETE,
            IngestionStatus.FAILED,
            IngestionStatus.CANCELLED,
        }
        if (self.status in terminal) != (self.completed_at is not None):
            raise ValueError("terminal ingestion states require completed_at")
        if self.status is IngestionStatus.FAILED and not self.failure_code:
            raise ValueError("failed ingestion runs require failure_code")
        return self


__all__ = [
    "IngestionRequest",
    "IngestionRun",
    "IngestionRunRef",
    "IngestionStatus",
    "SourceManifest",
    "SourceObjectRef",
]
