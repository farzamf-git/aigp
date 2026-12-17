"""Caching-owned configuration contracts."""

from __future__ import annotations

from pydantic import Field

from agentic_harness.shared.config.base import ConfigModel


class BaseCachingConfig(ConfigModel):
    """Portable exact, semantic, prompt, retrieval, and tool cache controls."""

    enabled: bool = False
    backend: str = Field(default="none", pattern="^(none|memory|dynamodb)$")
    namespace: str = "agentic-application"
    prompt_enabled: bool = True
    model_response_enabled: bool = False
    extraction_enabled: bool = False
    tool_results_enabled: bool = False
    retrieval_enabled: bool = False
    semantic_mode: str = Field(default="off", pattern="^(off|shadow|serve)$")
    semantic_backend: str = Field(
        default="none",
        pattern="^(none|memory|valkey|opensearch)$",
    )
    semantic_endpoint: str | None = None
    semantic_index_name: str = "agentic-semantic-cache"
    semantic_embedding_model_id: str = "amazon.titan-embed-text-v2:0"
    semantic_dimensions: int = Field(default=1024, ge=1, le=8192)
    semantic_similarity_threshold: float = Field(default=0.92, ge=0, le=1)
    embedding_ttl_seconds: int = Field(default=86_400, ge=1)
    require_identity_scope: bool = True
    require_authorizer: bool = True
    require_evidence: bool = True
    table_name: str | None = None
    hmac_secret_id: str | None = None
    valkey_host: str | None = None
    valkey_port: int = Field(default=6379, ge=1, le=65_535)
    valkey_tls: bool = True
    valkey_iam_auth: bool = True
    valkey_user: str | None = None
    valkey_index_name: str = "idx:agentic-semantic-cache"
    valkey_key_prefix: str = "agentic-cache:semantic:"


__all__ = ["BaseCachingConfig"]
