"""Provider-neutral certification of content-free context-compilation evidence."""

from __future__ import annotations

from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from typing import Any


@dataclass(frozen=True)
class ContextCompilationEvidenceProfile:
    """Application-supplied expectations for one compiled-context journey."""

    journey_id: str
    required_destinations: frozenset[str]
    expected_plan_ids: Mapping[str, str]
    required_reference_fields: frozenset[str]
    allowed_evidence_fields: frozenset[str]
    allowed_field_prefixes: tuple[str, ...] = ("agentic.", "gen_ai.")
    journey_field: str = "agentic.journey.id"
    outcome_field: str = "outcome"
    expected_outcome: str = "succeeded"
    destination_field: str = "destination"
    plan_id_field: str = "plan_id"
    plan_version_field: str = "plan_version"
    profile_field: str = "profile"
    tactic_count_field: str = "tactic_count"
    opaque_reference_prefix: str = "ref_"


@dataclass(frozen=True)
class ContextCompilationEvidenceEvaluation:
    """Deterministic, content-free result for one journey."""

    journey_id: str
    required_destinations: tuple[str, ...]
    observed_destinations: tuple[str, ...]
    events: tuple[dict[str, object], ...]
    gaps: tuple[str, ...]

    @property
    def event_count(self) -> int:
        return len(self.events)

    @property
    def complete(self) -> bool:
        return not self.gaps

    def as_dict(self) -> dict[str, object]:
        """Render the stable JSON evidence contract."""

        return {
            "journey_id": self.journey_id,
            "required_destinations": list(self.required_destinations),
            "observed_destinations": list(self.observed_destinations),
            "event_count": self.event_count,
            "events": list(self.events),
            "gaps": list(self.gaps),
            "complete": self.complete,
        }


def evaluate_context_compilation_evidence(
    events: Sequence[Mapping[str, Any]],
    profile: ContextCompilationEvidenceProfile,
) -> ContextCompilationEvidenceEvaluation:
    """Validate destination coverage, safe identity refs, and data minimization."""

    observed: set[str] = set()
    gaps: set[str] = set()
    summaries: list[dict[str, object]] = []
    allowed_fields = profile.allowed_evidence_fields | profile.required_reference_fields

    for event in events:
        attributes = event.get("attributes")
        if not isinstance(attributes, Mapping):
            gaps.add("context_event_malformed")
            continue
        destination = str(attributes.get(profile.destination_field) or "")
        destination_label = destination or "unknown"
        if destination:
            observed.add(destination)
        if attributes.get(profile.journey_field) != profile.journey_id:
            gaps.add(f"context_journey_mismatch:{destination_label}")
        if attributes.get(profile.outcome_field) != profile.expected_outcome:
            gaps.add(f"context_outcome_not_succeeded:{destination_label}")
        if attributes.get(profile.plan_id_field) != profile.expected_plan_ids.get(
            destination
        ):
            gaps.add(f"context_plan_mismatch:{destination_label}")
        if not attributes.get(profile.plan_version_field) or not attributes.get(
            profile.profile_field
        ):
            gaps.add(f"context_plan_metadata_missing:{destination_label}")
        tactic_count = attributes.get(profile.tactic_count_field)
        if not isinstance(tactic_count, int) or tactic_count < 1:
            gaps.add(f"context_tactics_missing:{destination_label}")

        missing_references = profile.required_reference_fields - attributes.keys()
        if missing_references:
            gaps.add(f"context_identity_references_missing:{destination_label}")
        elif any(
            not str(attributes[field]).startswith(profile.opaque_reference_prefix)
            for field in profile.required_reference_fields
        ):
            gaps.add(f"context_identity_reference_not_opaque:{destination_label}")

        unsafe_keys = {
            str(key)
            for key in attributes
            if key not in allowed_fields
            and not str(key).startswith(profile.allowed_field_prefixes)
        }
        if unsafe_keys:
            gaps.add(f"context_unapproved_telemetry_fields:{destination_label}")

        summaries.append(
            {
                "destination": destination,
                "profile": str(attributes.get(profile.profile_field) or ""),
                "plan_id": str(attributes.get(profile.plan_id_field) or ""),
                "plan_version": str(attributes.get(profile.plan_version_field) or ""),
                "tactic_count": tactic_count,
                "outcome": str(attributes.get(profile.outcome_field) or ""),
                "source": str(
                    event.get("source") or event.get("log_group") or ""
                ),
                "identity_reference_count": sum(
                    field in attributes for field in profile.required_reference_fields
                ),
            }
        )

    for destination in profile.required_destinations - observed:
        gaps.add(f"context_destination_missing:{destination}")
    return ContextCompilationEvidenceEvaluation(
        journey_id=profile.journey_id,
        required_destinations=tuple(sorted(profile.required_destinations)),
        observed_destinations=tuple(sorted(observed)),
        events=tuple(summaries),
        gaps=tuple(sorted(gaps)),
    )
