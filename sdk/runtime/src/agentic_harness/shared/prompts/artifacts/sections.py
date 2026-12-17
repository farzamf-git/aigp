"""Named, hashed sections used to compose a prompt."""

from __future__ import annotations

from pydantic import computed_field

from agentic_harness.shared.contracts import ImmutableSchema
from agentic_harness.shared.prompts.artifacts.hashing import content_hash
from agentic_harness.shared.prompts.artifacts.references import PromptReference


class PromptSection(ImmutableSchema):
    """A named prompt fragment whose identity is derived from its text."""

    name: str
    version: str = "v1"
    text: str
    sha256: str

    @classmethod
    def of(cls, name: str, text: str, version: str = "v1") -> PromptSection:
        """Build a section and calculate its content hash."""

        return cls(name=name, version=version, text=text, sha256=content_hash(text))

    @computed_field  # type: ignore[prop-decorator]
    @property
    def ref(self) -> str:
        """Return ``name/version@shorthash`` for this section."""

        return f"{self.name}/{self.version}@{self.sha256[:12]}"

    def reference(self, *, source: str | None = None) -> PromptReference:
        """Return this section's opaque reference."""

        return PromptReference(
            name=self.name,
            version=self.version,
            sha256=self.sha256,
            source=source,
        )


__all__ = ["PromptSection"]
