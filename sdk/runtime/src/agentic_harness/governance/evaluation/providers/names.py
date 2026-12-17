"""Current AgentCore managed-resource naming contracts."""

from __future__ import annotations

import re

_UNDERSCORE_NAME = re.compile(r"^[A-Za-z][A-Za-z0-9_]*$")


def managed_name(value: str, *, max_length: int = 48) -> str:
    """Return an AgentCore-safe name using only letters, digits, and underscores."""

    normalized = re.sub(r"[^A-Za-z0-9_]+", "_", value).strip("_")
    if not normalized or not normalized[0].isalpha():
        normalized = f"evaluation_{normalized}"
    normalized = normalized[:max_length]
    if not _UNDERSCORE_NAME.fullmatch(normalized):
        raise ValueError("managed resource name could not be normalized")
    return normalized


__all__ = ["managed_name"]
