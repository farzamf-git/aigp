"""Deterministic evidence-completeness evaluation."""

from __future__ import annotations

from enum import StrEnum

from pydantic import Field, computed_field

from agentic_harness.shared.contracts import ImmutableSchema
from agentic_harness.shared.observability.evidence.catalog import (
    CanonicalEventName,
    canonical_event_definition,
)
from agentic_harness.shared.observability.evidence.records import CanonicalEvidence


class EvidenceGapKind(StrEnum):
    """Why one required evidence point is incomplete."""

    MISSING_EVENT = "missing_event"
    MISSING_FIELDS = "missing_fields"
    INSUFFICIENT_OCCURRENCES = "insufficient_occurrences"


class EvidenceRequirement(ImmutableSchema):
    """One event/field coverage requirement for an application profile."""

    requirement_id: str = Field(
        min_length=1,
        max_length=128,
        pattern=r"^[a-zA-Z0-9_.:/-]+$",
    )
    event_names: frozenset[str] = Field(min_length=1)
    required_fields: frozenset[str] = Field(default_factory=frozenset)
    minimum_occurrences: int = Field(default=1, ge=1, le=10_000)

    @classmethod
    def canonical(
        cls,
        event: CanonicalEventName | str,
        *,
        requirement_id: str | None = None,
        minimum_occurrences: int = 1,
    ) -> EvidenceRequirement:
        """Build a requirement from the canonical event registry."""

        definition = canonical_event_definition(event)
        return cls(
            requirement_id=requirement_id or definition.name.value,
            event_names=frozenset({definition.name.value}),
            required_fields=definition.required_fields,
            minimum_occurrences=minimum_occurrences,
        )


class EvidenceGap(ImmutableSchema):
    """Actionable detail for one unsatisfied requirement."""

    requirement_id: str
    kind: EvidenceGapKind
    event_names: frozenset[str]
    missing_fields: frozenset[str] = Field(default_factory=frozenset)
    observed_occurrences: int = Field(default=0, ge=0)
    complete_occurrences: int = Field(default=0, ge=0)
    required_occurrences: int = Field(default=1, ge=1)


class CompletenessEvaluation(ImmutableSchema):
    """Coverage result for exactly one journey."""

    journey_id: str | None = None
    requirement_count: int = Field(ge=0)
    satisfied_count: int = Field(ge=0)
    observed_event_count: int = Field(ge=0)
    gaps: tuple[EvidenceGap, ...] = ()

    @computed_field
    @property
    def complete(self) -> bool:
        """Whether every declared evidence requirement was satisfied."""

        return not self.gaps and self.satisfied_count == self.requirement_count

    @computed_field
    @property
    def score(self) -> float:
        """Requirement coverage in ``[0, 1]``; an empty profile is complete."""

        if self.requirement_count == 0:
            return 1.0
        return self.satisfied_count / self.requirement_count


def evaluate_completeness(
    evidence: tuple[CanonicalEvidence, ...] | list[CanonicalEvidence],
    requirements: tuple[EvidenceRequirement, ...] | list[EvidenceRequirement],
    *,
    journey_id: str | None = None,
) -> CompletenessEvaluation:
    """Evaluate one journey without combining evidence from separate journeys."""

    all_evidence = tuple(evidence)
    all_requirements = tuple(requirements)
    requirement_ids = [item.requirement_id for item in all_requirements]
    if len(requirement_ids) != len(set(requirement_ids)):
        raise ValueError("evidence requirement_id values must be unique")
    available_journeys = {item.journey.journey_id for item in all_evidence}
    if journey_id is None:
        if len(available_journeys) > 1:
            raise ValueError("journey_id is required when evidence spans multiple journeys")
        resolved_journey_id = next(iter(available_journeys), None)
    else:
        resolved_journey_id = journey_id
    selected = tuple(
        item
        for item in all_evidence
        if resolved_journey_id is None or item.journey.journey_id == resolved_journey_id
    )

    gaps: list[EvidenceGap] = []
    satisfied = 0
    for requirement in all_requirements:
        candidates = tuple(item for item in selected if item.event in requirement.event_names)
        complete_candidates = tuple(
            item for item in candidates if requirement.required_fields <= item.present_fields()
        )
        if len(complete_candidates) >= requirement.minimum_occurrences:
            satisfied += 1
            continue
        if not candidates:
            kind = EvidenceGapKind.MISSING_EVENT
            missing_fields = requirement.required_fields
        elif complete_candidates:
            kind = EvidenceGapKind.INSUFFICIENT_OCCURRENCES
            missing_fields = frozenset()
        else:
            kind = EvidenceGapKind.MISSING_FIELDS
            missing_fields = min(
                (
                    requirement.required_fields - candidate.present_fields()
                    for candidate in candidates
                ),
                key=len,
            )
        gaps.append(
            EvidenceGap(
                requirement_id=requirement.requirement_id,
                kind=kind,
                event_names=requirement.event_names,
                missing_fields=missing_fields,
                observed_occurrences=len(candidates),
                complete_occurrences=len(complete_candidates),
                required_occurrences=requirement.minimum_occurrences,
            )
        )

    return CompletenessEvaluation(
        journey_id=resolved_journey_id,
        requirement_count=len(all_requirements),
        satisfied_count=satisfied,
        observed_event_count=len(selected),
        gaps=tuple(gaps),
    )
