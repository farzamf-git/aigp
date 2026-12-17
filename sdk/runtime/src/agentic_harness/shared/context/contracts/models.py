"""Immutable contracts for provider-neutral context compilation."""

from __future__ import annotations

import hashlib
import json
import math
from datetime import UTC, datetime
from enum import StrEnum
from typing import Any

from pydantic import Field, field_validator, model_validator

from agentic_harness.shared.contracts import ImmutableSchema, SafeReference


def utc_now() -> datetime:
    """Return a timezone-aware UTC timestamp."""

    return datetime.now(UTC)


class ContextSourceKind(StrEnum):
    """Stable source categories understood by the compiler."""

    REQUEST = "request"
    CONVERSATION = "conversation"
    MEMORY = "memory"
    TOOL = "tool"
    ARTIFACT = "artifact"
    REGISTRY = "registry"
    DURABLE = "durable"
    HITL = "hitl"
    APPLICATION = "application"


class ContextTrustLevel(StrEnum):
    """Increasing trust attached to a fragment by its owning adapter."""

    UNTRUSTED = "untrusted"
    AUTHENTICATED = "authenticated"
    TRUSTED = "trusted"
    SYSTEM = "system"


class InstructionAuthority(StrEnum):
    """Whether text is data or may carry an instruction."""

    DATA = "data"
    USER = "user"
    DEVELOPER = "developer"
    SYSTEM = "system"


class ContextBoundaryDisposition(StrEnum):
    """How one dynamic-context boundary was satisfied."""

    COMPILED = "compiled"
    NO_DYNAMIC_CONTEXT = "no_dynamic_context"


_TRUST_RANK = {
    ContextTrustLevel.UNTRUSTED: 0,
    ContextTrustLevel.AUTHENTICATED: 1,
    ContextTrustLevel.TRUSTED: 2,
    ContextTrustLevel.SYSTEM: 3,
}


class ContextSourceRef(ImmutableSchema):
    """Content-free provenance for one context source."""

    source_id: str = Field(min_length=1, max_length=256)
    kind: ContextSourceKind
    version: str = Field(default="v1", min_length=1, max_length=64)
    provider: str | None = Field(default=None, min_length=1, max_length=128)
    reference: SafeReference | None = None


class ContextFragment(ImmutableSchema):
    """One typed fragment before compilation.

    ``content`` is deliberately excluded from repr and evidence. Source
    adapters remain responsible for assigning trust and sensitivity labels.
    """

    fragment_id: str = Field(min_length=1, max_length=256)
    source: ContextSourceRef
    slot: str = Field(min_length=1, max_length=128, pattern=r"^[a-z][a-z0-9_.-]*$")
    content: Any = Field(repr=False)
    trust: ContextTrustLevel = ContextTrustLevel.UNTRUSTED
    instruction_authority: InstructionAuthority = InstructionAuthority.DATA
    sensitivity: frozenset[str] = Field(default_factory=frozenset)
    priority: int = Field(default=50, ge=0, le=100)
    occurred_at: datetime = Field(default_factory=utc_now)
    valid_until: datetime | None = None
    supersedes: tuple[str, ...] = ()
    content_reference: SafeReference | None = None
    metadata: dict[str, str | int | float | bool] = Field(default_factory=dict)

    @field_validator("occurred_at", "valid_until")
    @classmethod
    def _timezone_required(cls, value: datetime | None) -> datetime | None:
        if value is not None and (value.tzinfo is None or value.utcoffset() is None):
            raise ValueError("context timestamps must be timezone-aware")
        return value

    @model_validator(mode="after")
    def _validate_temporal_order(self) -> ContextFragment:
        if self.valid_until is not None and self.valid_until < self.occurred_at:
            raise ValueError("valid_until must not precede occurred_at")
        if self.fragment_id in self.supersedes:
            raise ValueError("a context fragment cannot supersede itself")
        return self

    @property
    def digest(self) -> str:
        """Return a deterministic content digest without exposing content."""

        encoded = json.dumps(
            self.content,
            default=str,
            ensure_ascii=False,
            separators=(",", ":"),
            sort_keys=True,
        ).encode("utf-8")
        return hashlib.sha256(encoded).hexdigest()

    @property
    def estimated_tokens(self) -> int:
        """Return a conservative tokenizer-independent estimate."""

        encoded = json.dumps(
            self.content,
            default=str,
            ensure_ascii=False,
            separators=(",", ":"),
            sort_keys=True,
        )
        return max(1, math.ceil(len(encoded) / 4))


class ContextDestination(ImmutableSchema):
    """Declared receiving boundary and its hard limits."""

    component: str = Field(min_length=1, max_length=128)
    purpose: str = Field(min_length=1, max_length=128)
    target_ref: str | None = Field(default=None, min_length=1, max_length=512)
    allowed_slots: tuple[str, ...] = Field(min_length=1)
    allowed_fields: dict[str, tuple[str, ...]] = Field(default_factory=dict)
    allowed_sensitivity: frozenset[str] = Field(default_factory=frozenset)
    minimum_trust: ContextTrustLevel = ContextTrustLevel.AUTHENTICATED
    max_serialized_bytes: int = Field(default=128_000, ge=1)
    max_estimated_tokens: int = Field(default=24_000, ge=1)
    max_fragments: int = Field(default=256, ge=1)

    @model_validator(mode="after")
    def _field_slots_must_be_declared(self) -> ContextDestination:
        undeclared = set(self.allowed_fields) - set(self.allowed_slots)
        if undeclared:
            raise ValueError(
                "allowed_fields contains undeclared slots: " + ", ".join(sorted(undeclared))
            )
        return self

    def accepts_trust(self, trust: ContextTrustLevel) -> bool:
        """Return whether ``trust`` meets this destination's minimum."""

        return _TRUST_RANK[trust] >= _TRUST_RANK[self.minimum_trust]


class DelegationManifest(ImmutableSchema):
    """Least-privilege context contract for one compilation boundary."""

    manifest_id: str = Field(min_length=1, max_length=256)
    destination: ContextDestination
    allowed_source_kinds: frozenset[ContextSourceKind] = Field(min_length=1)
    principal_ref: SafeReference | None = None
    agent_ref: SafeReference | None = None
    workload_ref: SafeReference | None = None
    job_ref: SafeReference | None = None
    authority_ref: SafeReference | None = None
    decision_ref: SafeReference | None = None
    require_authorization: bool = True

    @property
    def evidence_references(self) -> tuple[SafeReference, ...]:
        """Return only opaque references safe for evidence."""

        return tuple(
            reference
            for reference in (
                self.principal_ref,
                self.agent_ref,
                self.workload_ref,
                self.job_ref,
                self.authority_ref,
                self.decision_ref,
            )
            if reference is not None
        )


class ContextTacticSpec(ImmutableSchema):
    """One versioned, configurable tactic in a compilation plan."""

    name: str = Field(min_length=1, max_length=128)
    version: str = Field(default="v1", min_length=1, max_length=64)
    enabled: bool = True
    options: dict[str, Any] = Field(default_factory=dict)


class ContextCompilationPlan(ImmutableSchema):
    """Immutable compilation recipe selected by the consuming application."""

    plan_id: str = Field(min_length=1, max_length=256)
    version: str = Field(default="v1", min_length=1, max_length=64)
    profile: str = Field(default="exact-secure", min_length=1, max_length=64)
    manifest: DelegationManifest
    tactics: tuple[ContextTacticSpec, ...] = ()
    fail_closed: bool = True


class CompiledContextSection(ImmutableSchema):
    """One prompt-ready or handoff-ready compiled slot."""

    name: str
    text: str = Field(repr=False)
    fragment_ids: tuple[str, ...]
    source_kinds: tuple[ContextSourceKind, ...]
    estimated_tokens: int = Field(ge=0)
    digest: str


class ContextCompilationEvidence(ImmutableSchema):
    """Content-free proof of a compiler decision."""

    plan_id: str
    plan_version: str
    profile: str
    destination: str
    outcome: str
    input_fragments: int = Field(ge=0)
    output_fragments: int = Field(ge=0)
    dropped_fragments: int = Field(ge=0)
    transformed_fragments: int = Field(ge=0)
    output_bytes: int = Field(ge=0)
    output_tokens: int = Field(ge=0)
    tactic_names: tuple[str, ...]
    reason_code: str | None = None
    references: tuple[SafeReference, ...] = ()


class CompiledContextView(ImmutableSchema):
    """A bounded compiled view plus content-free evidence."""

    plan_id: str
    plan_version: str
    profile: str
    destination: str
    sections: tuple[CompiledContextSection, ...]
    digest: str
    serialized_bytes: int = Field(ge=0)
    estimated_tokens: int = Field(ge=0)
    evidence: ContextCompilationEvidence

    @property
    def view_ref(self) -> str:
        """Return a compact reference suitable for prompt evidence."""

        return f"context/{self.plan_id}/{self.plan_version}@{self.digest[:12]}"

    def section(self, name: str) -> CompiledContextSection | None:
        """Return a named compiled section."""

        return next((section for section in self.sections if section.name == name), None)


class ContextBoundaryProof(ImmutableSchema):
    """Content-free proof required at prompt, model, and handoff boundaries."""

    boundary_id: str = Field(
        min_length=1,
        max_length=256,
        pattern=r"^[a-z][a-z0-9_.:-]*$",
    )
    disposition: ContextBoundaryDisposition
    context_view_ref: str | None = Field(default=None, min_length=1, max_length=512)
    context_digest: str | None = Field(default=None, pattern=r"^[0-9a-f]{64}$")
    rationale: str | None = Field(default=None, min_length=20, max_length=512)

    @model_validator(mode="after")
    def validate_disposition(self) -> ContextBoundaryProof:
        """Require either compiled provenance or a reviewed context-free rationale."""

        if self.disposition is ContextBoundaryDisposition.COMPILED:
            if not self.context_view_ref or not self.context_digest:
                raise ValueError(
                    "compiled context boundary proof requires view reference and digest"
                )
            if self.rationale is not None:
                raise ValueError("compiled context boundary proof cannot carry a rationale")
        else:
            if self.context_view_ref is not None or self.context_digest is not None:
                raise ValueError(
                    "no-dynamic-context proof cannot carry compiled context provenance"
                )
            if self.rationale is None:
                raise ValueError(
                    "no-dynamic-context proof requires an explicit reviewed rationale"
                )
        return self

    @classmethod
    def from_view(
        cls,
        boundary_id: str,
        view: CompiledContextView,
    ) -> ContextBoundaryProof:
        """Bind a boundary to one authorized compiled view."""

        return cls(
            boundary_id=boundary_id,
            disposition=ContextBoundaryDisposition.COMPILED,
            context_view_ref=view.view_ref,
            context_digest=view.digest,
        )

    @classmethod
    def from_compiled_prompt(
        cls,
        boundary_id: str,
        prompt: Any,
    ) -> ContextBoundaryProof:
        """Bind a model boundary to a prompt assembled from a compiled view."""

        return cls(
            boundary_id=boundary_id,
            disposition=ContextBoundaryDisposition.COMPILED,
            context_view_ref=str(prompt.context_view_ref),
            context_digest=str(prompt.context_digest),
        )

    @classmethod
    def no_dynamic_context(
        cls,
        boundary_id: str,
        *,
        rationale: str,
    ) -> ContextBoundaryProof:
        """Declare a reviewed boundary that carries no dynamic context."""

        return cls(
            boundary_id=boundary_id,
            disposition=ContextBoundaryDisposition.NO_DYNAMIC_CONTEXT,
            rationale=rationale,
        )

    def require_boundary(self, expected_boundary_id: str) -> None:
        """Fail closed when proof is replayed at another boundary."""

        if self.boundary_id != expected_boundary_id:
            raise ValueError(
                f"context boundary proof is for {self.boundary_id!r}, "
                f"not {expected_boundary_id!r}"
            )

    def evidence_attributes(self) -> dict[str, str]:
        """Return content-free attributes suitable for logs, metrics, and traces."""

        attributes = {
            "context_boundary_id": self.boundary_id,
            "context_boundary_disposition": self.disposition.value,
        }
        if self.context_view_ref is not None:
            attributes["context_view_ref"] = self.context_view_ref
        if self.context_digest is not None:
            attributes["context_digest"] = self.context_digest
        return attributes


__all__ = [
    "CompiledContextSection",
    "CompiledContextView",
    "ContextBoundaryDisposition",
    "ContextBoundaryProof",
    "ContextCompilationEvidence",
    "ContextCompilationPlan",
    "ContextDestination",
    "ContextFragment",
    "ContextSourceKind",
    "ContextSourceRef",
    "ContextTacticSpec",
    "ContextTrustLevel",
    "DelegationManifest",
    "InstructionAuthority",
]
