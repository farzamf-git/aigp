"""Caller intent and separately trusted retrieval-scope contracts."""

from __future__ import annotations

from datetime import datetime
from enum import StrEnum

from pydantic import Field, model_validator

from agentic_harness.execution.rag.contracts.corpus import RetrievalStrategy
from agentic_harness.shared.contracts import ImmutableSchema

type FilterScalar = str | int | float | bool


class FilterOperator(StrEnum):
    """Portable pre-retrieval metadata predicates."""

    EQUALS = "equals"
    NOT_EQUALS = "not_equals"
    IN = "in"
    NOT_IN = "not_in"
    CONTAINS = "contains"


class TrustedFilter(ImmutableSchema):
    """A mandatory filter derived by trusted identity and policy code."""

    key: str = Field(min_length=1, max_length=128, pattern=r"^[A-Za-z0-9_.-]+$")
    operator: FilterOperator
    value: FilterScalar | tuple[FilterScalar, ...]

    @model_validator(mode="after")
    def validate_operator_value(self) -> TrustedFilter:
        sequence_operators = {FilterOperator.IN, FilterOperator.NOT_IN}
        is_sequence = isinstance(self.value, tuple)
        if self.operator in sequence_operators and (not is_sequence or not self.value):
            raise ValueError(f"{self.operator} requires a non-empty tuple value")
        if self.operator not in sequence_operators and is_sequence:
            raise ValueError(f"{self.operator} requires a scalar value")
        return self


class RAGToolRequest(ImmutableSchema):
    """Untrusted caller-controlled intent for the ``knowledge.retrieve`` tool."""

    query: str = Field(min_length=1, max_length=4_000, repr=False)
    requested_corpus_alias: str = Field(
        min_length=1,
        max_length=128,
        pattern=r"^[a-z0-9][a-z0-9._-]*$",
    )
    requested_purpose: str = Field(min_length=1, max_length=128)
    requested_strategy: RetrievalStrategy = RetrievalStrategy.RETRIEVE
    requested_results: int | None = Field(default=None, ge=1, le=100)
    conversation_reference: str | None = Field(default=None, min_length=1, max_length=256)


class RAGInvocationContext(ImmutableSchema):
    """Opaque, verified invocation references supplied by the host integration."""

    journey_ref: str = Field(min_length=1, max_length=256)
    principal_ref: str = Field(min_length=1, max_length=256)
    authority_ref: str = Field(min_length=1, max_length=256)
    authority_version: int = Field(ge=1)
    application_ref: str = Field(min_length=1, max_length=256)
    application_job_ref: str = Field(min_length=1, max_length=256)
    agent_ref: str = Field(min_length=1, max_length=256)
    workload_ref: str = Field(min_length=1, max_length=512)


class TrustedRetrievalScope(ImmutableSchema):
    """Effective scope produced only by verified identity and policy integrations."""

    security_domain_ref: str = Field(min_length=1, max_length=256)
    tenant_ref: str | None = Field(default=None, min_length=1, max_length=256)
    principal_ref: str = Field(min_length=1, max_length=256)
    authority_ref: str = Field(min_length=1, max_length=256)
    authority_version: int = Field(ge=1)
    application_ref: str = Field(min_length=1, max_length=256)
    application_job_ref: str = Field(min_length=1, max_length=256)
    agent_ref: str = Field(min_length=1, max_length=256)
    workload_ref: str = Field(min_length=1, max_length=512)
    permitted_corpora: tuple[str, ...] = Field(min_length=1)
    mandatory_filters: tuple[TrustedFilter, ...] = ()
    effective_corpus_alias: str = Field(min_length=1, max_length=128)
    effective_purpose: str = Field(min_length=1, max_length=128)
    effective_strategy: RetrievalStrategy
    max_results: int = Field(default=10, ge=1, le=100)
    expires_at: datetime

    @model_validator(mode="after")
    def validate_effective_corpus(self) -> TrustedRetrievalScope:
        if self.effective_corpus_alias not in self.permitted_corpora:
            raise ValueError("effective corpus must be present in permitted_corpora")
        if len(set(self.permitted_corpora)) != len(self.permitted_corpora):
            raise ValueError("permitted corpora must be unique")
        return self


class DocumentContentRequest(ImmutableSchema):
    """Caller intent to read bounded source content after an earlier citation."""

    corpus_alias: str = Field(min_length=1, max_length=128)
    source_ref: str = Field(min_length=1, max_length=512)
    citation_ref: str = Field(min_length=1, max_length=256)
    purpose: str = Field(min_length=1, max_length=128)
    max_characters: int = Field(default=8_000, ge=1, le=100_000)


__all__ = [
    "DocumentContentRequest",
    "FilterOperator",
    "FilterScalar",
    "RAGInvocationContext",
    "RAGToolRequest",
    "TrustedFilter",
    "TrustedRetrievalScope",
]
