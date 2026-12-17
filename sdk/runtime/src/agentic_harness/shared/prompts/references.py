"""Governed logical prompt-reference catalog."""

from __future__ import annotations

from collections.abc import Callable, Iterable

from pydantic import Field

from agentic_harness.shared.contracts import ImmutableSchema

ArtifactResolver = Callable[[str, str | None], object]


class PromptReferenceSpec(ImmutableSchema):
    """One logical prompt reference and the artifacts it represents."""

    reference: str = Field(min_length=1, max_length=512)
    artifact_names: tuple[str, ...] = Field(min_length=1)
    version: str | None = Field(default=None, min_length=1, max_length=128)
    active: bool = True
    compatible_targets: tuple[str, ...] = ()


class PromptReferenceCatalog:
    """Validate reference existence, activation, artifacts, and target fit."""

    def __init__(
        self,
        specs: Iterable[PromptReferenceSpec] = (),
        *,
        artifact_resolver: ArtifactResolver | None = None,
    ) -> None:
        materialized = tuple(specs)
        self._specs = {spec.reference: spec for spec in materialized}
        if len(self._specs) != len(materialized):
            raise ValueError("prompt reference catalog contains duplicate references")
        self._artifact_resolver = artifact_resolver

    def validate(self, reference: str, *, target_name: str) -> tuple[tuple[str, str], ...]:
        """Return stable violations for one target binding."""

        spec = self._specs.get(reference)
        if spec is None:
            return (("prompt_reference_unknown", "prompt_ref"),)
        if not spec.active:
            return (("prompt_reference_inactive", "prompt_ref"),)
        if spec.compatible_targets and target_name not in spec.compatible_targets:
            return (("prompt_reference_incompatible", "prompt_ref"),)
        if self._artifact_resolver is None:
            return ()
        try:
            for artifact_name in spec.artifact_names:
                self._artifact_resolver(artifact_name, spec.version)
        except Exception:
            return (("prompt_artifact_unavailable", "prompt_ref"),)
        return ()


__all__ = ["ArtifactResolver", "PromptReferenceCatalog", "PromptReferenceSpec"]
