"""Deterministic accuracy checks for correlated telemetry evidence."""

from __future__ import annotations

import re

from pydantic import Field, computed_field, model_validator

from agentic_harness.shared.contracts import ImmutableSchema

_TRACE_ID = re.compile(r"^[0-9a-f]{32}$")
_SPAN_ID = re.compile(r"^[0-9a-f]{16}$")
_UNSAFE_REFERENCE_FRAGMENTS = ("@", "arn:", "http://", "https://")


class TelemetrySpanObservation(ImmutableSchema):
    """One normalized span used for provider-neutral evidence validation."""

    component: str = Field(min_length=1, max_length=128)
    source: str = Field(min_length=1, max_length=2048)
    name: str = Field(min_length=1, max_length=256)
    trace_id: str
    span_id: str
    parent_span_id: str | None = None
    start_time_unix_nano: int = Field(ge=0)
    end_time_unix_nano: int = Field(ge=0)
    duration_nano: int = Field(ge=0)
    status_code: str | None = Field(default=None, max_length=32)
    journey_id: str | None = Field(default=None, max_length=256)
    session_id: str | None = Field(default=None, max_length=256)
    application_owned: bool = False
    identity: dict[str, str | int] = Field(default_factory=dict)

    @model_validator(mode="after")
    def _validate_span_shape(self) -> TelemetrySpanObservation:
        if not _TRACE_ID.fullmatch(self.trace_id):
            raise ValueError("trace_id must be 32 lowercase hexadecimal characters")
        if not _SPAN_ID.fullmatch(self.span_id):
            raise ValueError("span_id must be 16 lowercase hexadecimal characters")
        if self.parent_span_id is not None and not _SPAN_ID.fullmatch(self.parent_span_id):
            raise ValueError("parent_span_id must be 16 lowercase hexadecimal characters")
        return self


class TelemetryAccuracyProfile(ImmutableSchema):
    """Portable expectations for one end-to-end journey."""

    journey_id: str = Field(min_length=1, max_length=256)
    required_components: frozenset[str] = Field(min_length=1)
    required_span_prefixes: frozenset[str] = Field(default_factory=frozenset)
    identity_required_components: frozenset[str] = Field(default_factory=frozenset)
    required_identity_fields: frozenset[str] = Field(
        default_factory=lambda: frozenset(
            {
                "principal_ref",
                "tenant_ref",
                "job_ref",
                "authority_ref",
                "authority_version",
                "agent_ref",
                "workload_ref",
            }
        )
    )
    stable_identity_fields: frozenset[str] = Field(
        default_factory=lambda: frozenset(
            {
                "principal_ref",
                "tenant_ref",
                "job_ref",
                "authority_ref",
                "authority_version",
            }
        )
    )
    component_stable_identity_fields: frozenset[str] = Field(
        default_factory=lambda: frozenset(
            {
                "agent_ref",
                "workload_ref",
                "runtime_ref",
            }
        )
    )
    expected_identity: dict[str, str | int] = Field(default_factory=dict)
    maximum_duration_error_nano: int = Field(default=1_000_000, ge=0)
    require_shared_trace: bool = True
    reject_error_status: bool = True


class TelemetryAccuracyEvaluation(ImmutableSchema):
    """Machine-readable result of validating one journey's telemetry."""

    journey_id: str
    span_count: int = Field(ge=0)
    application_span_count: int = Field(ge=0)
    trace_count: int = Field(ge=0)
    observed_components: frozenset[str] = Field(default_factory=frozenset)
    identity_components: frozenset[str] = Field(default_factory=frozenset)
    gaps: tuple[str, ...] = ()

    @computed_field
    @property
    def complete(self) -> bool:
        """Whether telemetry is structurally accurate and fully correlated."""

        return not self.gaps


def _unsafe_reference(value: object) -> bool:
    if not isinstance(value, str):
        return False
    lowered = value.lower()
    return any(fragment in lowered for fragment in _UNSAFE_REFERENCE_FRAGMENTS)


def evaluate_telemetry_accuracy(
    observations: tuple[TelemetrySpanObservation, ...] | list[TelemetrySpanObservation],
    profile: TelemetryAccuracyProfile,
) -> TelemetryAccuracyEvaluation:
    """Validate timing, topology, journey correlation, and identity continuity."""

    spans = tuple(observations)
    application_spans = tuple(item for item in spans if item.application_owned)
    gaps: set[str] = set()
    observed_components = frozenset(item.component for item in spans)
    missing_components = profile.required_components - observed_components
    for component in missing_components:
        gaps.add(f"component_missing:{component}")
    for prefix in profile.required_span_prefixes:
        if not any(span.name == prefix or span.name.startswith(f"{prefix}.") for span in spans):
            gaps.add(f"span_prefix_missing:{prefix}")

    span_keys: set[tuple[str, str]] = set()
    for span in spans:
        span_key = (span.trace_id, span.span_id)
        if span_key in span_keys:
            gaps.add(f"duplicate_span_id:{span.trace_id}:{span.span_id}")
        span_keys.add(span_key)
        calculated = span.end_time_unix_nano - span.start_time_unix_nano
        if calculated < 0:
            gaps.add(f"negative_time_range:{span.component}:{span.name}")
        elif abs(calculated - span.duration_nano) > profile.maximum_duration_error_nano:
            gaps.add(f"duration_mismatch:{span.component}:{span.name}")
        if profile.reject_error_status and str(span.status_code or "").upper() == "ERROR":
            gaps.add(f"error_span:{span.component}:{span.name}")

    for span in application_spans:
        if span.journey_id != profile.journey_id:
            gaps.add(f"journey_mismatch:{span.component}:{span.name}")

    identity_by_component: dict[str, list[dict[str, str | int]]] = {}
    for span in application_spans:
        if span.identity:
            identity_by_component.setdefault(span.component, []).append(span.identity)
    identity_components = frozenset(identity_by_component)

    required_identity_components = (
        profile.identity_required_components or profile.required_components
    )
    for component in required_identity_components - identity_components:
        gaps.add(f"identity_component_missing:{component}")

    stable_values: dict[str, set[str]] = {field: set() for field in profile.stable_identity_fields}
    for component in required_identity_components:
        identities = identity_by_component.get(component, ())
        if not identities:
            continue
        complete = False
        for identity in identities:
            missing = profile.required_identity_fields - identity.keys()
            if not missing:
                complete = True
            for field in profile.stable_identity_fields:
                value = identity.get(field)
                if value is not None:
                    stable_values[field].add(str(value))
            for field, value in identity.items():
                if field.endswith("_ref") and _unsafe_reference(value):
                    gaps.add(f"unsafe_identity_reference:{component}:{field}")
        if not complete:
            gaps.add(f"identity_fields_missing:{component}")
        for field in profile.component_stable_identity_fields:
            values = {
                str(identity[field]) for identity in identities if identity.get(field) is not None
            }
            if len(values) > 1:
                gaps.add(f"component_identity_inconsistent:{component}:{field}")

    for field, values in stable_values.items():
        if len(values) > 1:
            gaps.add(f"identity_inconsistent:{field}")
        expected = profile.expected_identity.get(field)
        if expected is not None and values != {str(expected)}:
            gaps.add(f"identity_expected_value_mismatch:{field}")

    if profile.require_shared_trace:
        traces_by_component = {
            component: {span.trace_id for span in spans if span.component == component}
            for component in profile.required_components
        }
        populated = tuple(values for values in traces_by_component.values() if values)
        if populated and not set.intersection(*populated):
            gaps.add("required_components_do_not_share_trace")

    return TelemetryAccuracyEvaluation(
        journey_id=profile.journey_id,
        span_count=len(spans),
        application_span_count=len(application_spans),
        trace_count=len({item.trace_id for item in spans}),
        observed_components=observed_components,
        identity_components=identity_components,
        gaps=tuple(sorted(gaps)),
    )
