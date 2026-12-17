"""Provider-neutral contracts for production artifact parity evidence."""

from __future__ import annotations

import hashlib
import json
from dataclasses import dataclass
from enum import StrEnum


class ArtifactKind(StrEnum):
    """Artifact definitions understood by the local parity scanner."""

    DOCKERFILE = "dockerfile"
    CODEBUILD_BUILDSPEC = "codebuild-buildspec"


@dataclass(frozen=True, slots=True, order=True)
class ArtifactFinding:
    """One deterministic artifact validation failure."""

    code: str
    message: str
    line: int | None = None


@dataclass(frozen=True, slots=True, order=True)
class BuildspecPhase:
    """One declared build phase and its statically visible command count."""

    name: str
    command_count: int


@dataclass(frozen=True, slots=True, order=True)
class GeneratedCopySource:
    """One generated Docker build-context input and its preparation contract."""

    source: str
    reason: str


@dataclass(frozen=True, slots=True)
class ArtifactRecord:
    """Static parity evidence for one repository artifact definition."""

    kind: ArtifactKind
    path: str
    source_digest: str
    findings: tuple[ArtifactFinding, ...] = ()
    command: str | None = None
    exemption_reason: str | None = None
    local_copy_sources: tuple[str, ...] = ()
    generated_copy_sources: tuple[GeneratedCopySource, ...] = ()
    phases: tuple[BuildspecPhase, ...] = ()

    @property
    def valid(self) -> bool:
        """Return whether the artifact passed all parity checks."""

        return not self.findings

    def canonical_payload(self) -> dict[str, object]:
        """Return root-independent, JSON-compatible deterministic evidence."""

        return {
            "command": self.command,
            "exemption_reason": self.exemption_reason,
            "findings": [
                {
                    "code": finding.code,
                    "line": finding.line,
                    "message": finding.message,
                }
                for finding in self.findings
            ],
            "kind": self.kind.value,
            "generated_copy_sources": [
                {"reason": item.reason, "source": item.source}
                for item in self.generated_copy_sources
            ],
            "local_copy_sources": list(self.local_copy_sources),
            "path": self.path,
            "phases": [
                {"command_count": phase.command_count, "name": phase.name} for phase in self.phases
            ],
            "source_digest": self.source_digest,
        }


@dataclass(frozen=True, slots=True)
class ArtifactInventory:
    """Ordered artifact parity evidence and its canonical content digest."""

    artifacts: tuple[ArtifactRecord, ...]

    @property
    def valid(self) -> bool:
        """Return whether every discovered artifact passed validation."""

        return all(artifact.valid for artifact in self.artifacts)

    @property
    def digest(self) -> str:
        """Return a stable SHA-256 digest independent of checkout location."""

        payload = {
            "artifacts": [artifact.canonical_payload() for artifact in self.artifacts],
            "schema_version": "1",
        }
        encoded = json.dumps(
            payload,
            ensure_ascii=False,
            separators=(",", ":"),
            sort_keys=True,
        ).encode("utf-8")
        return hashlib.sha256(encoded).hexdigest()

    def raise_for_errors(self) -> None:
        """Raise one deterministic error containing every parity failure."""

        failures = [
            (
                f"{artifact.path}"
                f"{f':{finding.line}' if finding.line is not None else ''}: "
                f"{finding.code}: {finding.message}"
            )
            for artifact in self.artifacts
            for finding in artifact.findings
        ]
        if failures:
            raise ArtifactParityError("\n".join(failures))


class ArtifactParityError(ValueError):
    """Raised when an artifact inventory contains parity failures."""
