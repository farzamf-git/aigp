"""Prompt capability admission integration."""

from __future__ import annotations

from agentic_harness.control_plane.registry.registration.manifests import (
    ModelTargetManifest,
    RegistrationManifest,
)
from agentic_harness.shared.prompts import PromptReferenceCatalog


def prompt_reference_validator(catalog: PromptReferenceCatalog):
    """Build a Registry admission validator backed by Prompt Management."""

    def validate(manifest: RegistrationManifest) -> tuple[tuple[str, str], ...]:
        if not isinstance(manifest, ModelTargetManifest) or not manifest.prompt_ref:
            return ()
        return catalog.validate(manifest.prompt_ref, target_name=manifest.name)

    return validate


__all__ = ["prompt_reference_validator"]
