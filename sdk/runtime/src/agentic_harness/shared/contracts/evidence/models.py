"""Immutable, bounded models for safe evidence exchange."""

from __future__ import annotations

from collections.abc import Mapping
from datetime import UTC, datetime

from pydantic import (
    Field,
    StrictBool,
    StrictFloat,
    StrictInt,
    StrictStr,
    field_validator,
    model_validator,
)

from agentic_harness.shared.contracts.evidence.versioning import (
    EVIDENCE_SCHEMA_VERSION,
    INTEGRATION_STATUS_SCHEMA_VERSION,
    SchemaVersion,
)
from agentic_harness.shared.contracts.schema import ImmutableSchema

_NAME_PATTERN = r"^[a-z][a-z0-9_.-]{0,127}$"
_PURPOSE_PATTERN = r"^[a-z][a-z0-9_./:-]{0,127}$"
_VERSION_LABEL_PATTERN = r"^[A-Za-z0-9][A-Za-z0-9_.:-]{0,63}$"
_REFERENCE_VALUE_PATTERN = r"^[^\s]{8,512}$"
_EVENT_ID_PATTERN = r"^[A-Za-z0-9][A-Za-z0-9_.:-]{7,255}$"

type EvidenceScalar = StrictStr | StrictInt | StrictFloat | StrictBool | None
type EvidenceValue = EvidenceScalar | tuple[EvidenceScalar, ...]


class SafeReference(ImmutableSchema):
    """Opaque, purpose-separated reference safe for cross-package evidence."""

    value: str = Field(pattern=_REFERENCE_VALUE_PATTERN)
    kind: str = Field(pattern=_NAME_PATTERN)
    purpose: str = Field(pattern=_PURPOSE_PATTERN)
    algorithm: str = Field(default="opaque", pattern=_NAME_PATTERN)
    key_version: str = Field(default="v1", pattern=_VERSION_LABEL_PATTERN)
    purpose_version: str = Field(default="v1", pattern=_VERSION_LABEL_PATTERN)
    environment: str = Field(pattern=_NAME_PATTERN)
    security_domain: str = Field(pattern=_NAME_PATTERN)


class EvidenceAttribute(ImmutableSchema):
    """One bounded immutable evidence field."""

    name: str = Field(pattern=_NAME_PATTERN)
    value: EvidenceValue


class EvidenceEnvelope(ImmutableSchema):
    """A versioned immutable event shared through generic evidence ports."""

    schema_version: SchemaVersion = EVIDENCE_SCHEMA_VERSION
    event_id: str = Field(pattern=_EVENT_ID_PATTERN)
    event_type: str = Field(pattern=_NAME_PATTERN)
    occurred_at: datetime = Field(default_factory=lambda: datetime.now(UTC))
    producer: str = Field(pattern=_NAME_PATTERN)
    references: tuple[SafeReference, ...] = ()
    attributes: tuple[EvidenceAttribute, ...] = ()

    @field_validator("occurred_at")
    @classmethod
    def _require_timezone(cls, value: datetime) -> datetime:
        if value.tzinfo is None or value.utcoffset() is None:
            raise ValueError("occurred_at must be timezone-aware")
        return value

    @model_validator(mode="after")
    def _require_unique_entries(self) -> EvidenceEnvelope:
        attribute_names = tuple(attribute.name for attribute in self.attributes)
        if len(attribute_names) != len(set(attribute_names)):
            raise ValueError("evidence attribute names must be unique")
        reference_keys = tuple(
            (
                reference.value,
                reference.purpose,
                reference.kind,
                reference.algorithm,
                reference.key_version,
                reference.purpose_version,
                reference.environment,
                reference.security_domain,
            )
            for reference in self.references
        )
        if len(reference_keys) != len(set(reference_keys)):
            raise ValueError("evidence references must not contain exact duplicates")
        return self

    @classmethod
    def from_mapping(
        cls,
        *,
        event_id: str,
        event_type: str,
        producer: str,
        attributes: Mapping[str, EvidenceValue],
        references: tuple[SafeReference, ...] = (),
        occurred_at: datetime | None = None,
        schema_version: SchemaVersion = EVIDENCE_SCHEMA_VERSION,
    ) -> EvidenceEnvelope:
        """Build an envelope while freezing an input mapping into a tuple."""

        values: dict[str, object] = {
            "schema_version": schema_version,
            "event_id": event_id,
            "event_type": event_type,
            "producer": producer,
            "references": references,
            "attributes": tuple(
                EvidenceAttribute(name=name, value=value)
                for name, value in sorted(attributes.items())
            ),
        }
        if occurred_at is not None:
            values["occurred_at"] = occurred_at
        return cls.model_validate(values)

    def attribute(self, name: str) -> EvidenceValue | None:
        """Return a named attribute value, or ``None`` when absent."""

        return next(
            (attribute.value for attribute in self.attributes if attribute.name == name),
            None,
        )


class IntegrationStatus(ImmutableSchema):
    """Non-secret adoption status for one optional or required integration."""

    schema_version: SchemaVersion = INTEGRATION_STATUS_SCHEMA_VERSION
    integration: str = Field(pattern=_NAME_PATTERN)
    consumer: str | None = Field(default=None, pattern=_NAME_PATTERN)
    provider: str | None = Field(default=None, pattern=_NAME_PATTERN)
    required: bool = True
    installed: bool = False
    configured: bool = False
    wired: bool = False
    tested: bool = False
    live_certified: bool = False
    live_certification_required: bool = False
    adapter: str | None = Field(default=None, pattern=_PURPOSE_PATTERN)
    detail: str | None = Field(default=None, min_length=1, max_length=512)

    @model_validator(mode="after")
    def _require_monotonic_adoption(self) -> IntegrationStatus:
        if (self.consumer is None) is not (self.provider is None):
            raise ValueError("consumer and provider must be supplied together")
        stages = (
            ("configured", self.configured, self.installed),
            ("wired", self.wired, self.configured),
            ("tested", self.tested, self.wired),
            ("live_certified", self.live_certified, self.tested),
        )
        for stage, enabled, prerequisite in stages:
            if enabled and not prerequisite:
                raise ValueError(f"{stage} requires the preceding adoption stage")
        if self.wired and self.adapter is None:
            raise ValueError("wired integration requires an adapter reference")
        return self

    @property
    def key(self) -> tuple[str, str, str]:
        """Return a deterministic composition-registry key."""

        return self.integration, self.consumer or "", self.provider or ""

    @property
    def registered(self) -> bool:
        """Compatibility alias for composition registries."""

        return self.wired

    @property
    def complete(self) -> bool:
        """Return whether all required adoption stages are satisfied."""

        if not self.required:
            return True
        base_complete = self.installed and self.configured and self.wired and self.tested
        return base_complete and (self.live_certified or not self.live_certification_required)

    def manifest(self) -> dict[str, bool | str | None]:
        """Return a stable non-secret adoption representation."""

        return {
            "name": self.integration,
            "consumer": self.consumer,
            "provider": self.provider,
            "required": self.required,
            "installed": self.installed,
            "configured": self.configured,
            "wired": self.wired,
            "registered": self.registered,
            "tested": self.tested,
            "live_certified": self.live_certified,
            "live_certification_required": self.live_certification_required,
            "adapter": self.adapter,
            "complete": self.complete,
        }


__all__ = [
    "EvidenceAttribute",
    "EvidenceEnvelope",
    "EvidenceScalar",
    "EvidenceValue",
    "IntegrationStatus",
    "SafeReference",
]
