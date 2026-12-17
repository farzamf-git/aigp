"""CI-owned configuration contracts."""

from __future__ import annotations

from agentic_harness.shared.config.base import ConfigModel


class BaseCiConfig(ConfigModel):
    """Portable continuous-integration and release-evidence controls."""

    enabled: bool = True
    require_evaluation: bool = True
    require_managed_evaluation_for_release: bool = True
    policy_id: str = "agentic-release@v1"
    evidence_directory: str = "build/release"


__all__ = ["BaseCiConfig"]
