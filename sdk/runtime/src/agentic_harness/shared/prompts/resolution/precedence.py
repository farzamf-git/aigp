"""Version-selection rules for explicit and active prompt versions."""

from __future__ import annotations

from collections.abc import Mapping


def select_prompt_version(
    name: str,
    requested: str | None,
    active_versions: Mapping[str, str],
) -> str:
    """Prefer an explicit version, otherwise require a host-owned active version."""

    if requested is not None:
        return requested
    try:
        return active_versions[name]
    except KeyError:
        known = sorted(active_versions)
        raise KeyError(f"unknown prompt agent '{name}' (known: {known})") from None


__all__ = ["select_prompt_version"]
