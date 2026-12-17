"""SDK-independent adapter for request-scoped AgentCore config bundles."""

from __future__ import annotations

from collections.abc import Callable, Mapping

from agentic_harness.shared.prompts.artifacts.hashing import content_hash
from agentic_harness.shared.prompts.artifacts.models import PromptArtifact


class AgentCoreConfigBundleProvider:
    """Project an injected AgentCore config bundle into prompt artifacts.

    The host owns AgentCore SDK access and injects a bundle loader. This module
    understands only the stable ``{"prompts": {name: value}}`` projection.
    Provider failure is fail-open so normal versioned resolution remains usable.
    """

    def __init__(
        self,
        bundle_loader: Callable[[], Mapping[str, object] | None],
        *,
        reference_loader: Callable[[], str | None] | None = None,
    ) -> None:
        self._bundle_loader = bundle_loader
        self._reference_loader = reference_loader

    def resolve(self, name: str) -> PromptArtifact | None:
        """Return a request-scoped optimized prompt when the bundle defines it."""

        try:
            bundle = self._bundle_loader() or {}
            prompts = bundle.get("prompts")
            if not isinstance(prompts, Mapping):
                return None
            value = prompts.get(name)
            if isinstance(value, str):
                text = value
                version = "optimized"
            elif isinstance(value, Mapping) and isinstance(value.get("text"), str):
                text = value["text"]
                version = str(value.get("version") or "optimized")
            else:
                return None
            source = "agentcore-config-bundle"
            if self._reference_loader is not None:
                reference = self._reference_loader()
                if reference:
                    source = f"{source}:{reference}"
            return PromptArtifact(
                name=name,
                version=version,
                text=text,
                sha256=content_hash(text),
                source=source,
            )
        except Exception:  # noqa: BLE001 - optimization cannot break base resolution.
            return None


__all__ = ["AgentCoreConfigBundleProvider"]
