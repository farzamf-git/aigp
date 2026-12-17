"""Provider-neutral, privacy-safe inference evidence projection."""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any

_SAFE_FIELDS = (
    "journey_id",
    "tenant_ref",
    "principal_ref",
    "agent_ref",
    "workload_ref",
    "job_ref",
    "authority_ref",
    "authority_version",
    "decision_ref",
    "target_ref",
)


@dataclass(frozen=True, slots=True)
class InferenceEvidence:
    """Opaque references propagated through inference events and spans."""

    journey_id: str | None = None
    tenant_ref: str | None = None
    principal_ref: str | None = None
    agent_ref: str | None = None
    workload_ref: str | None = None
    job_ref: str | None = None
    authority_ref: str | None = None
    authority_version: int | None = None
    decision_ref: str | None = None
    target_ref: str | None = None

    def as_event_attributes(self) -> dict[str, str | int]:
        """Return an allow-listed scalar projection."""

        return safe_evidence_fields(self)


def safe_evidence_fields(evidence: Any | None) -> dict[str, str | int]:
    """Read only known opaque references from a structural context object."""

    if evidence is None:
        return {}
    fields: dict[str, str | int] = {}
    for name in _SAFE_FIELDS:
        value = evidence.get(name) if isinstance(evidence, dict) else getattr(evidence, name, None)
        if isinstance(value, str) and value:
            fields[name] = value[:512]
        elif name == "authority_version" and isinstance(value, int) and value >= 1:
            fields[name] = value
    return fields
