"""Version negotiation primitives for provider-neutral evidence schemas."""

from __future__ import annotations

from pydantic import Field

from agentic_harness.shared.contracts.schema import ImmutableSchema

_NAME_PATTERN = r"^[a-z][a-z0-9_.-]{0,127}$"


class SchemaVersion(ImmutableSchema):
    """A named major/minor schema version."""

    name: str = Field(pattern=_NAME_PATTERN)
    major: int = Field(ge=1)
    minor: int = Field(default=0, ge=0)

    @property
    def version(self) -> str:
        """Return the compact version label."""

        return f"v{self.major}.{self.minor}"

    @property
    def ref(self) -> str:
        """Return the stable ``<name>@<version>`` reference."""

        return f"{self.name}@{self.version}"

    def can_read(self, produced: SchemaVersion) -> bool:
        """Return whether this consumer version can read ``produced``."""

        return (
            self.name == produced.name
            and self.major == produced.major
            and produced.minor <= self.minor
        )


def require_compatible_version(
    produced: SchemaVersion,
    *,
    supported: SchemaVersion,
) -> None:
    """Raise when ``supported`` cannot read ``produced``."""

    if not supported.can_read(produced):
        raise ValueError(
            f"incompatible schema version: produced={produced.ref}, supported={supported.ref}"
        )


EVIDENCE_SCHEMA_VERSION = SchemaVersion(name="agentic.evidence", major=1, minor=0)
INTEGRATION_STATUS_SCHEMA_VERSION = SchemaVersion(
    name="agentic.integration-status",
    major=1,
    minor=0,
)

__all__ = [
    "EVIDENCE_SCHEMA_VERSION",
    "INTEGRATION_STATUS_SCHEMA_VERSION",
    "SchemaVersion",
    "require_compatible_version",
]
