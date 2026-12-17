"""Stable event names emitted by the Prompt capability."""

from __future__ import annotations

from enum import StrEnum


class PromptLifecycleEvent(StrEnum):
    """Content-free prompt lifecycle event names."""

    COMPOSED = "prompt.composed"
    RESOLVE_COMPLETED = "prompt.resolve.completed"
    RESOLVE_FAILED = "prompt.resolve.failed"
    QUALITY_CHECKED = "prompt.quality.checked"
    PUBLISHED = "prompt.published"
    ACTIVATED = "prompt.activated"
    ROLLED_BACK = "prompt.rolled_back"


__all__ = ["PromptLifecycleEvent"]
