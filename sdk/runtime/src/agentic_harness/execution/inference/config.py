"""Inference-owned configuration primitives."""

from __future__ import annotations

from pydantic import Field

from agentic_harness.shared.config import ConfigModel
from agentic_harness.shared.contracts.inference import InferenceApi


class BaseInferenceConfig(ConfigModel):
    """Portable model-invocation constraints, independent of target selection."""

    default_api: InferenceApi = InferenceApi.CONVERSE
    max_output_tokens: int = Field(default=2_000, ge=1, le=65_536)
    require_explicit_max_tokens: bool = True
    streaming_enabled: bool = False


__all__ = ["BaseInferenceConfig"]
