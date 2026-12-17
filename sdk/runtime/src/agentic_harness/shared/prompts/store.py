"""Compatibility facade for prompt stores and the S3 provider adapter."""

from agentic_harness.shared.prompts.integrations.aws.s3 import S3PromptStore
from agentic_harness.shared.prompts.stores import (
    LocalPromptStore,
    MemoryPromptStore,
    PromptStore,
    PromptStoreError,
)

__all__ = [
    "LocalPromptStore",
    "MemoryPromptStore",
    "PromptStore",
    "PromptStoreError",
    "S3PromptStore",
]
