"""Provider-neutral certification of telemetry exporter delivery windows."""

from __future__ import annotations

from datetime import UTC, datetime
from enum import StrEnum

from pydantic import Field, computed_field, field_validator, model_validator

from agentic_harness.shared.contracts import ImmutableSchema


class TelemetryDeliveryStatus(StrEnum):
    """Normalized result of inspecting one exporter delivery route."""

    CLEAR = "clear"
    RETRYING = "retrying"
    REJECTED = "rejected"
    UNAVAILABLE = "unavailable"


class TelemetryDeliveryRequirement(ImmutableSchema):
    """One producer/signal/provider route that certification must inspect."""

    component: str = Field(min_length=1, max_length=128)
    signal: str = Field(min_length=1, max_length=64)
    provider: str | None = Field(default=None, min_length=1, max_length=128)


class TelemetryDeliveryObservation(ImmutableSchema):
    """Content-free result from querying one exporter over a bounded window.

    ``CLEAR`` means the host successfully inspected the complete declared
    window and found no terminal exporter rejection. It does not claim that
    every emitted item reached the provider; span/log/metric completeness must
    be certified independently.
    """

    component: str = Field(min_length=1, max_length=128)
    signal: str = Field(min_length=1, max_length=64)
    provider: str = Field(min_length=1, max_length=128)
    source_ref: str = Field(min_length=1, max_length=256)
    window_started_at: datetime
    window_ended_at: datetime
    status: TelemetryDeliveryStatus
    affected_items: int = Field(default=0, ge=0)
    reason_code: str | None = Field(default=None, min_length=1, max_length=128)

    @field_validator("window_started_at", "window_ended_at")
    @classmethod
    def _require_aware_utc(cls, value: datetime) -> datetime:
        if value.tzinfo is None or value.utcoffset() is None:
            raise ValueError("telemetry delivery windows must be timezone-aware")
        return value.astimezone(UTC)

    @model_validator(mode="after")
    def _validate_status(self) -> TelemetryDeliveryObservation:
        if self.window_ended_at < self.window_started_at:
            raise ValueError("window_ended_at must not precede window_started_at")
        if self.status is TelemetryDeliveryStatus.CLEAR:
            if self.affected_items:
                raise ValueError("clear delivery observations cannot report affected items")
            if self.reason_code is not None:
                raise ValueError("clear delivery observations cannot report a reason code")
        elif self.reason_code is None:
            raise ValueError("non-clear delivery observations require a reason code")
        return self


class TelemetryDeliveryProfile(ImmutableSchema):
    """Portable requirements for one exact telemetry delivery window."""

    window_started_at: datetime
    window_ended_at: datetime
    requirements: tuple[TelemetryDeliveryRequirement, ...] = Field(min_length=1)
    reject_retrying: bool = False

    @field_validator("window_started_at", "window_ended_at")
    @classmethod
    def _require_aware_utc(cls, value: datetime) -> datetime:
        if value.tzinfo is None or value.utcoffset() is None:
            raise ValueError("telemetry delivery profile windows must be timezone-aware")
        return value.astimezone(UTC)

    @model_validator(mode="after")
    def _validate_profile(self) -> TelemetryDeliveryProfile:
        if self.window_ended_at < self.window_started_at:
            raise ValueError("window_ended_at must not precede window_started_at")
        keys = tuple(
            (requirement.component, requirement.signal, requirement.provider)
            for requirement in self.requirements
        )
        if len(keys) != len(set(keys)):
            raise ValueError("telemetry delivery requirements must be unique")
        return self


class TelemetryDeliveryEvaluation(ImmutableSchema):
    """Machine-readable exporter-health evaluation for one bounded window."""

    observation_count: int = Field(ge=0)
    clear_route_count: int = Field(ge=0)
    gaps: tuple[str, ...] = ()

    @computed_field
    @property
    def complete(self) -> bool:
        """Whether every route was inspected without a disallowed condition."""

        return not self.gaps


def _matches(
    observation: TelemetryDeliveryObservation,
    requirement: TelemetryDeliveryRequirement,
) -> bool:
    return (
        observation.component == requirement.component
        and observation.signal == requirement.signal
        and (requirement.provider is None or observation.provider == requirement.provider)
    )


def evaluate_telemetry_delivery(
    observations: tuple[TelemetryDeliveryObservation, ...]
    | list[TelemetryDeliveryObservation],
    profile: TelemetryDeliveryProfile,
) -> TelemetryDeliveryEvaluation:
    """Validate route coverage and terminal exporter health independently."""

    items = tuple(observations)
    gaps: set[str] = set()
    clear_routes = 0
    for requirement in profile.requirements:
        route = ":".join(
            value
            for value in (
                requirement.component,
                requirement.signal,
                requirement.provider,
            )
            if value is not None
        )
        matches = tuple(item for item in items if _matches(item, requirement))
        if not matches:
            gaps.add(f"delivery_route_missing:{route}")
            continue
        if not any(
            item.window_started_at <= profile.window_started_at
            and item.window_ended_at >= profile.window_ended_at
            for item in matches
        ):
            gaps.add(f"delivery_window_incomplete:{route}")
        statuses = {item.status for item in matches}
        if TelemetryDeliveryStatus.REJECTED in statuses:
            gaps.add(f"delivery_rejected:{route}")
        if TelemetryDeliveryStatus.UNAVAILABLE in statuses:
            gaps.add(f"delivery_unavailable:{route}")
        if profile.reject_retrying and TelemetryDeliveryStatus.RETRYING in statuses:
            gaps.add(f"delivery_retrying:{route}")
        if statuses == {TelemetryDeliveryStatus.CLEAR}:
            clear_routes += 1

    return TelemetryDeliveryEvaluation(
        observation_count=len(items),
        clear_route_count=clear_routes,
        gaps=tuple(sorted(gaps)),
    )
