"""Primary/fallback store resolution without application knowledge."""

from __future__ import annotations

import logging
from typing import NamedTuple

from agentic_harness.shared.prompts.stores.protocol import PromptStore, PromptStoreError

logger = logging.getLogger(__name__)


class PromptReadResult(NamedTuple):
    """One store read plus whether a fallback was required."""

    text: str
    source: str
    fallback_used: bool


def read_with_fallback(
    primary: PromptStore,
    fallback: PromptStore | None,
    rel_path: str,
) -> PromptReadResult:
    """Read primary, then fallback only when primary raises ``PromptStoreError``."""

    try:
        text, source = primary.read(rel_path)
        return PromptReadResult(text, source, False)
    except PromptStoreError:
        if fallback is None:
            raise
        logger.warning("primary prompt store failed for %s; using fallback", rel_path)
        text, source = fallback.read(rel_path)
        return PromptReadResult(text, source, True)


__all__ = ["PromptReadResult", "read_with_fallback"]
