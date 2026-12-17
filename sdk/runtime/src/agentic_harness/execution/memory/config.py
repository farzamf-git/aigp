"""Memory-owned configuration contracts."""

from __future__ import annotations

from pydantic import Field

from agentic_harness.shared.config.base import ConfigModel


class BaseMemoryConfig(ConfigModel):
    """Portable working/learning-memory selectors."""

    backend: str = "none"
    memory_id: str | None = None
    agent_memory_ids: dict[str, str] = Field(default_factory=dict)
    working_memory_id: str | None = None
    learning_memory_ids: dict[str, str] = Field(default_factory=dict)
    shared_memory_id: str | None = None
    enable_working_memory: bool = False
    enable_learning_writes: bool = False
    retrieval_mode: str = Field(default="off", pattern="^(off|shadow|advisory)$")
    top_k: int = Field(default=3, ge=1, le=100)
    enable_retrieval: bool = False
    prompt_cache_recall: bool = False
    ledger_backend: str = Field(default="none", pattern="^(none|memory|dynamodb)$")
    ledger_table: str = "agentic-memory-ledger"


__all__ = ["BaseMemoryConfig"]
