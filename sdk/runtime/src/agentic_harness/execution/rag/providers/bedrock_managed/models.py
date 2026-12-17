"""Provider-owned configuration and internal normalization models."""

from __future__ import annotations

import re
from collections.abc import Callable, Mapping
from dataclasses import dataclass, field
from enum import StrEnum

from agentic_harness.execution.rag.contracts import TrustedRetrievalScope

_KNOWLEDGE_BASE_ID = re.compile(
    r"^(?:[0-9A-Za-z]{10}|arn:aws(?:-[^:]+)?:bedrock:[a-z0-9-]{1,20}:"
    r"[0-9]{12}:knowledge-base/[0-9A-Za-z]{10})$"
)
_REGION = re.compile(r"^[a-z]{2}(?:-gov)?-[a-z]+-\d$")


class ManagedRerankingMode(StrEnum):
    """Provider-side reranking mode for managed search."""

    NONE = "NONE"
    MANAGED = "MANAGED"


UserContextResolver = Callable[[TrustedRetrievalScope], str | None]


@dataclass(frozen=True, slots=True)
class BedrockManagedKnowledgeBaseConfig:
    """Immutable provider binding to one exact managed knowledge base."""

    knowledge_base_id: str
    provider_target_ref: str
    region: str
    maximum_results: int = 20
    reranking_mode: ManagedRerankingMode = ManagedRerankingMode.NONE
    require_user_context: bool = True
    customer_managed_encryption: bool = True
    native_gateway_connector: bool = True
    request_interceptors: bool = True
    response_interceptors: bool = True
    guardrail_id: str | None = None
    guardrail_version: str | None = None
    connect_timeout_seconds: float = 5.0
    read_timeout_seconds: float = 20.0
    total_max_attempts: int = 4
    max_content_characters: int = 200_000

    def __post_init__(self) -> None:
        if not _KNOWLEDGE_BASE_ID.fullmatch(self.knowledge_base_id):
            raise ValueError("knowledge_base_id must be a Bedrock Knowledge Base id or ARN")
        if not self.provider_target_ref.strip() or len(self.provider_target_ref) > 512:
            raise ValueError("provider_target_ref must be between 1 and 512 characters")
        if not _REGION.fullmatch(self.region):
            raise ValueError("region must be an AWS region")
        if not 1 <= self.maximum_results <= 100:
            raise ValueError("maximum_results must be between 1 and 100")
        if not 1 <= self.total_max_attempts <= 6:
            raise ValueError("total_max_attempts must be between 1 and 6")
        if not 0.1 <= self.connect_timeout_seconds <= 30:
            raise ValueError("connect_timeout_seconds must be between 0.1 and 30")
        if not 0.1 <= self.read_timeout_seconds <= 120:
            raise ValueError("read_timeout_seconds must be between 0.1 and 120")
        if not 1_024 <= self.max_content_characters <= 200_000:
            raise ValueError("max_content_characters must be between 1024 and 200000")
        if bool(self.guardrail_id) != bool(self.guardrail_version):
            raise ValueError("guardrail_id and guardrail_version must be configured together")


@dataclass(frozen=True, slots=True)
class RawManagedRetrievalItem:
    """Internal normalized item before provider-neutral contract conversion."""

    rank: int
    content_type: str
    score: float | None
    truncated: bool
    content: str = field(repr=False)
    document_id: str | None = field(default=None, repr=False)
    location_type: str | None = None
    source_uri: str | None = field(default=None, repr=False)
    metadata: Mapping[str, object] = field(default_factory=dict, repr=False)


@dataclass(frozen=True, slots=True)
class RawManagedRetrieval:
    """Internal bounded response from one Retrieve invocation."""

    items: tuple[RawManagedRetrievalItem, ...]
    provider_request_id: str | None
    has_more: bool
