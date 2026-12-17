"""Immutable contracts for governed external context acquisition."""

from __future__ import annotations

import hashlib
from datetime import UTC, datetime
from enum import StrEnum

from pydantic import Field, field_validator, model_validator

from agentic_harness.shared.context.contracts import (
    ContextFragment,
    ContextSourceKind,
    ContextSourceRef,
    ContextTrustLevel,
    InstructionAuthority,
)
from agentic_harness.shared.contracts import ImmutableSchema, SafeReference


class ContextConnectionProfile(StrEnum):
    """Credential and trust profile for one context source."""

    PUBLIC_REFERENCE = "public_reference"
    WORKLOAD_READ = "workload_read"
    USER_DELEGATED = "user_delegated"


class ContextProviderKind(StrEnum):
    """Stable provider families supported by the source service."""

    CALLABLE = "callable"
    MCP = "mcp"
    AWS_MCP = "aws_mcp"
    ENTERPRISE_SEARCH = "enterprise_search"
    RAG_BRIDGE = "rag_bridge"


class ContextSourceDefinition(ImmutableSchema):
    """Application-approved source registration without credentials or endpoints."""

    source_id: str = Field(min_length=1, max_length=128, pattern=r"^[a-z][a-z0-9_.-]*$")
    provider: ContextProviderKind
    profile: ContextConnectionProfile
    version: str = Field(default="v1", min_length=1, max_length=64)
    enabled: bool = True
    trust: ContextTrustLevel = ContextTrustLevel.UNTRUSTED
    allowed_purposes: frozenset[str] = Field(min_length=1)
    allowed_destinations: frozenset[str] = Field(min_length=1)
    allowed_operations: frozenset[str] = Field(
        default_factory=lambda: frozenset({"search"})
    )
    max_query_characters: int = Field(default=4_000, ge=1, le=100_000)
    max_results: int = Field(default=8, ge=1, le=100)
    timeout_seconds: float = Field(default=8.0, gt=0.0, le=120.0)
    require_citations: bool = True
    require_user_context: bool = False
    operational_access: bool = False
    no_store: bool = True
    cache_ttl_seconds: int = Field(default=0, ge=0, le=86_400)
    allowed_sensitivity: frozenset[str] = Field(default_factory=frozenset)
    tool_name: str | None = Field(default=None, min_length=1, max_length=256)
    provider_reference: SafeReference | None = None

    @model_validator(mode="after")
    def validate_security_profile(self) -> ContextSourceDefinition:
        """Reject source declarations that weaken their selected trust profile."""

        if self.profile is ContextConnectionProfile.PUBLIC_REFERENCE:
            if self.operational_access:
                raise ValueError("public-reference sources cannot enable operational access")
            if self.require_user_context:
                raise ValueError("public-reference sources cannot require delegated user context")
            if self.trust is not ContextTrustLevel.UNTRUSTED:
                raise ValueError("public-reference sources must remain untrusted data")
        if self.profile is ContextConnectionProfile.USER_DELEGATED:
            if not self.require_user_context:
                raise ValueError("user-delegated sources must require user context")
            if self.trust is ContextTrustLevel.UNTRUSTED:
                raise ValueError("user-delegated sources must authenticate their provider")
        if self.cache_ttl_seconds and self.no_store:
            raise ValueError("no-store sources cannot declare a cache TTL")
        if self.provider in {
            ContextProviderKind.MCP,
            ContextProviderKind.AWS_MCP,
        } and self.tool_name is None:
            raise ValueError("MCP sources require an exact tool_name")
        return self


class ContextSourceQuery(ImmutableSchema):
    """Caller intent; protected scope and provider filters are deliberately absent."""

    query_id: str = Field(min_length=8, max_length=256)
    source_id: str = Field(min_length=1, max_length=128)
    purpose: str = Field(min_length=1, max_length=128)
    destination: str = Field(min_length=1, max_length=128)
    query: str = Field(min_length=1, max_length=100_000, repr=False)
    operation: str = Field(default="search", min_length=1, max_length=64)
    max_results: int = Field(default=5, ge=1, le=100)
    page_token: str | None = Field(default=None, min_length=1, max_length=2_048, repr=False)


class TrustedContextScope(ImmutableSchema):
    """Server-derived identity and authority scope for one source invocation."""

    security_domain_ref: SafeReference
    tenant_ref: SafeReference
    principal_ref: SafeReference | None = None
    agent_ref: SafeReference
    workload_ref: SafeReference
    job_ref: SafeReference
    authority_ref: SafeReference
    authority_version: int = Field(ge=1)
    policy_session_ref: SafeReference | None = None
    group_refs: tuple[SafeReference, ...] = ()

    @property
    def evidence_references(self) -> tuple[SafeReference, ...]:
        """Return only opaque references safe for evidence and cache scoping."""

        return tuple(
            reference
            for reference in (
                self.security_domain_ref,
                self.tenant_ref,
                self.principal_ref,
                self.agent_ref,
                self.workload_ref,
                self.job_ref,
                self.authority_ref,
                self.policy_session_ref,
                *self.group_refs,
            )
            if reference is not None
        )


class ContextCitation(ImmutableSchema):
    """Provider-neutral citation safe to carry beside transient source text."""

    citation_ref: str = Field(min_length=1, max_length=256)
    source_ref: str = Field(min_length=1, max_length=1_024)
    display_label: str = Field(min_length=1, max_length=256)
    source_revision_ref: str | None = Field(default=None, min_length=1, max_length=256)
    page: int | None = Field(default=None, ge=1)
    section: str | None = Field(default=None, max_length=256)
    verified: bool = False


class ContextSourceItem(ImmutableSchema):
    """One normalized transient result before Context compilation."""

    item_ref: str = Field(min_length=1, max_length=256)
    text: str = Field(min_length=1, max_length=100_000, exclude=True, repr=False)
    citation: ContextCitation | None = None
    sensitivity: frozenset[str] = Field(default_factory=frozenset)
    confidence: float | None = Field(default=None, ge=0.0, le=1.0)
    occurred_at: datetime = Field(default_factory=lambda: datetime.now(UTC))
    valid_until: datetime | None = None
    metadata: dict[str, str | int | float | bool] = Field(default_factory=dict)

    @field_validator("occurred_at", "valid_until")
    @classmethod
    def require_timezone(cls, value: datetime | None) -> datetime | None:
        if value is not None and (value.tzinfo is None or value.utcoffset() is None):
            raise ValueError("context source timestamps must be timezone-aware")
        return value

    @model_validator(mode="after")
    def validate_temporal_order(self) -> ContextSourceItem:
        if self.valid_until is not None and self.valid_until < self.occurred_at:
            raise ValueError("valid_until must not precede occurred_at")
        return self

    def explicit_cache_payload(self) -> dict[str, object]:
        """Return cache-authorized payload; default serialization omits text."""

        payload = self.model_dump(mode="json")
        payload["text"] = self.text
        return payload


class ContextAbstentionCode(StrEnum):
    """Stable no-result outcomes."""

    NO_RESULTS = "no_results"
    INSUFFICIENT_RELEVANCE = "insufficient_relevance"
    UNSAFE_RESULTS = "unsafe_results"
    SOURCE_UNAVAILABLE = "source_unavailable"


class ContextSourceAbstention(ImmutableSchema):
    """Explicit no-result outcome rather than fabricated context."""

    code: ContextAbstentionCode
    reason: str = Field(min_length=1, max_length=256)


class ContextSourceBatch(ImmutableSchema):
    """Normalized source response that still requires compilation."""

    query_id: str
    source_id: str
    source_version: str
    provider: ContextProviderKind
    policy_decision_ref: str = Field(min_length=1, max_length=256)
    authority_ref: SafeReference
    authority_version: int = Field(ge=1)
    items: tuple[ContextSourceItem, ...] = ()
    abstention: ContextSourceAbstention | None = None
    next_page_token: str | None = Field(default=None, min_length=1, max_length=2_048, repr=False)
    provider_request_ref: str | None = Field(default=None, min_length=1, max_length=256)
    cache_hit: bool = False

    @model_validator(mode="after")
    def validate_outcome(self) -> ContextSourceBatch:
        if bool(self.items) == (self.abstention is not None):
            raise ValueError("context source batch requires items or one abstention")
        return self

    def to_fragments(
        self,
        *,
        definition: ContextSourceDefinition,
        slot: str = "external_context",
        priority: int = 60,
    ) -> tuple[ContextFragment, ...]:
        """Project the authorized result into compiler-owned fragments."""

        fragments: list[ContextFragment] = []
        for item in self.items:
            fragment_digest = hashlib.sha256(
                f"{self.source_id}\0{item.item_ref}".encode()
            ).hexdigest()[:32]
            content: dict[str, object] = {"text": item.text}
            if item.citation is not None:
                content["citation"] = item.citation.model_dump(mode="json")
            fragments.append(
                ContextFragment(
                    fragment_id=f"context-source-{fragment_digest}",
                    source=ContextSourceRef(
                        source_id=self.source_id,
                        kind=ContextSourceKind.TOOL,
                        version=self.source_version,
                        provider=self.provider.value,
                        reference=definition.provider_reference,
                    ),
                    slot=slot,
                    content=content,
                    trust=definition.trust,
                    instruction_authority=InstructionAuthority.DATA,
                    sensitivity=item.sensitivity,
                    priority=priority,
                    occurred_at=item.occurred_at,
                    valid_until=item.valid_until,
                    metadata={
                        **item.metadata,
                        "citation_verified": bool(
                            item.citation is not None and item.citation.verified
                        ),
                        "authority_version": self.authority_version,
                    },
                )
            )
        return tuple(fragments)

    def explicit_cache_payload(self) -> dict[str, object]:
        """Return an explicit payload for an approved encrypted/private cache."""

        payload = self.model_dump(mode="json")
        payload["items"] = [item.explicit_cache_payload() for item in self.items]
        return payload


class ContextSourceAuthorization(ImmutableSchema):
    """One source-access decision returned by Identity/Policy integration."""

    allowed: bool
    decision_ref: str = Field(min_length=1, max_length=256)
    reason_code: str = Field(min_length=1, max_length=128)


class ContextSourceEvidence(ImmutableSchema):
    """Content-free source lifecycle evidence."""

    query_id: str
    source_id: str
    source_version: str
    provider: ContextProviderKind
    profile: ContextConnectionProfile
    purpose: str
    destination: str
    operation: str
    outcome: str
    result_count: int = Field(ge=0)
    cache_hit: bool
    latency_ms: float = Field(ge=0.0)
    reason_code: str | None = None
    references: tuple[SafeReference, ...] = ()


__all__ = [
    "ContextAbstentionCode",
    "ContextCitation",
    "ContextConnectionProfile",
    "ContextProviderKind",
    "ContextSourceAbstention",
    "ContextSourceAuthorization",
    "ContextSourceBatch",
    "ContextSourceDefinition",
    "ContextSourceEvidence",
    "ContextSourceItem",
    "ContextSourceQuery",
    "TrustedContextScope",
]
