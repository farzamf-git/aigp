"""Privacy-safe projections from authoritative CI decisions."""

from __future__ import annotations

import re
from datetime import datetime
from uuid import uuid4

from agentic_harness.shared.contracts import EvidenceEnvelope, SafeReference, TelemetrySink
from agentic_harness_delivery.ci.contracts.evidence import CheckEvidence
from agentic_harness_delivery.ci.contracts.releases import ReleaseCandidate

_SAFE_NAME = r"^[a-zA-Z0-9][a-zA-Z0-9_.:/@+-]{0,255}$"


def release_candidate_evidence(
    candidate: ReleaseCandidate,
    *,
    references: tuple[SafeReference, ...],
    event_id: str | None = None,
    occurred_at: datetime | None = None,
) -> EvidenceEnvelope:
    """Project a release candidate without exposing revision or candidate IDs."""

    safe_references = _require_purpose_separated_references(references)
    return EvidenceEnvelope.from_mapping(
        event_id=event_id or f"ci-release-{uuid4()}",
        event_type="delivery.ci.release-candidate",
        producer="agentic.ci",
        references=safe_references,
        attributes={
            "artifact_count": len(candidate.artifacts),
            "check_count": len(candidate.checks),
            "evaluation_status": candidate.evaluation.status.value,
            "evaluation_suite": _classification(candidate.evaluation.suite),
            "outcome": "eligible",
            "policy_ref": _classification(candidate.policy_id),
            "schema_version": candidate.schema_version,
        },
        occurred_at=occurred_at,
    )


def adoption_gate_evidence(
    result: CheckEvidence,
    *,
    references: tuple[SafeReference, ...],
    event_id: str | None = None,
    occurred_at: datetime | None = None,
) -> EvidenceEnvelope:
    """Project a full-adoption gate outcome without embedding its manifest."""

    safe_references = _require_purpose_separated_references(references)
    return EvidenceEnvelope.from_mapping(
        event_id=event_id or f"ci-adoption-{uuid4()}",
        event_type="delivery.ci.adoption-conformance",
        producer="agentic.ci",
        references=safe_references,
        attributes={
            "check_id": _classification(result.check_id),
            "outcome": result.status.value,
        },
        occurred_at=occurred_at,
    )


def publish_release_candidate_evidence(
    candidate: ReleaseCandidate,
    *,
    references: tuple[SafeReference, ...],
    sink: TelemetrySink,
) -> EvidenceEnvelope:
    """Publish a best-effort mirror that cannot change release eligibility."""

    evidence = release_candidate_evidence(candidate, references=references)
    try:
        sink.event(evidence)
    except Exception:  # noqa: BLE001 - telemetry is not release authority
        pass
    return evidence


def _classification(value: str) -> str:
    return value if re.fullmatch(_SAFE_NAME, value) else "unclassified"


def _require_purpose_separated_references(
    references: tuple[SafeReference, ...],
) -> tuple[SafeReference, ...]:
    if not references:
        raise ValueError("delivery evidence requires at least one safe reference")
    unsafe_algorithms = {"identity", "none", "plain", "plaintext", "raw"}
    if any(reference.algorithm.lower() in unsafe_algorithms for reference in references):
        raise ValueError("delivery evidence references must not use a raw algorithm")
    values = tuple(reference.value for reference in references)
    if len(values) != len(set(values)):
        raise ValueError("delivery evidence references must be purpose-separated")
    return references


__all__ = [
    "adoption_gate_evidence",
    "publish_release_candidate_evidence",
    "release_candidate_evidence",
]
