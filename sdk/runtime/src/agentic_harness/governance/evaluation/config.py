"""Evaluation-owned configuration contracts."""

from __future__ import annotations

from agentic_harness.shared.config.base import ConfigModel


class BaseEvaluationConfig(ConfigModel):
    """Portable deterministic plus LLM-judge evaluation controls."""

    use_llm: bool = False
    block_on_high: bool = True


__all__ = ["BaseEvaluationConfig"]
