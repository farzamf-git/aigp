"""Explicit provider capability declarations used for fail-closed composition."""

from __future__ import annotations

from pydantic import Field

from agentic_harness.shared.contracts import ImmutableSchema


class RAGProviderCapabilities(ImmutableSchema):
    """Truthful feature and security capabilities of one provider adapter."""

    semantic_search: bool = True
    hybrid_search: bool = False
    metadata_prefiltering: bool = False
    document_acl_prefiltering: bool = False
    realtime_acl_verification: bool = False
    reranking: bool = False
    agentic_multi_hop: bool = False
    streaming: bool = False
    provider_generation: bool = False
    incremental_ingestion: bool = False
    deletion_propagation: bool = False
    source_citations: bool = True
    customer_managed_encryption: bool = False
    native_gateway_connector: bool = False
    request_interceptors: bool = False
    response_interceptors: bool = False
    multimodal_ingestion: bool = False
    multimodal_retrieval: bool = False
    supported_query_languages: tuple[str, ...] = ("und",)
    supported_content_types: tuple[str, ...] = ("text/plain",)
    data_residency_regions: tuple[str, ...] = ()
    extensions: frozenset[str] = Field(default_factory=frozenset)

    def enabled_names(self) -> frozenset[str]:
        """Return stable names for boolean capabilities plus declared extensions."""

        boolean_names = {
            name
            for name in (
                "semantic_search",
                "hybrid_search",
                "metadata_prefiltering",
                "document_acl_prefiltering",
                "realtime_acl_verification",
                "reranking",
                "agentic_multi_hop",
                "streaming",
                "provider_generation",
                "incremental_ingestion",
                "deletion_propagation",
                "source_citations",
                "customer_managed_encryption",
                "native_gateway_connector",
                "request_interceptors",
                "response_interceptors",
                "multimodal_ingestion",
                "multimodal_retrieval",
            )
            if getattr(self, name)
        }
        return frozenset(boolean_names) | self.extensions


__all__ = ["RAGProviderCapabilities"]
