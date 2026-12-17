"""Compatibility facade for composition and resolution."""

from agentic_harness.shared.prompts.composition.composer import compose
from agentic_harness.shared.prompts.resolution.resolver import PromptResolver

__all__ = ["PromptResolver", "compose"]
