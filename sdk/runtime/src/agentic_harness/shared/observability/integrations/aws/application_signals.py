"""CloudWatch Application Signals service-observability specifications."""

from __future__ import annotations

from enum import StrEnum

from pydantic import Field, model_validator

from agentic_harness.shared.contracts import ImmutableSchema


class ServiceDiscoveryMode(StrEnum):
    """How a deployment adapter enables Application Signals."""

    MANUAL = "manual"
    AUTO_INSTRUMENTATION = "auto_instrumentation"


class ServiceLevelIndicatorKind(StrEnum):
    """Portable Application Signals SLI families."""

    AVAILABILITY = "availability"
    LATENCY = "latency"


class ServiceLevelObjectiveSpec(ImmutableSchema):
    """A provider-neutral service-level objective declaration."""

    objective_id: str = Field(pattern=r"^[a-z][a-z0-9_.-]{0,127}$")
    service_ref: str = Field(min_length=1, max_length=256)
    operation: str | None = Field(default=None, max_length=256)
    indicator: ServiceLevelIndicatorKind
    attainment_goal: float = Field(ge=0.0, le=100.0)
    warning_threshold: float | None = Field(default=None, ge=0.0, le=100.0)
    period_hours: int = Field(default=720, ge=1, le=8_760)
    latency_threshold_ms: int | None = Field(default=None, ge=1, le=3_600_000)

    @model_validator(mode="after")
    def _validate_indicator(self) -> ServiceLevelObjectiveSpec:
        if (
            self.indicator is ServiceLevelIndicatorKind.LATENCY
            and self.latency_threshold_ms is None
        ):
            raise ValueError("latency SLOs require latency_threshold_ms")
        if (
            self.indicator is ServiceLevelIndicatorKind.AVAILABILITY
            and self.latency_threshold_ms is not None
        ):
            raise ValueError("availability SLOs do not accept latency_threshold_ms")
        if self.warning_threshold is not None and self.warning_threshold > self.attainment_goal:
            raise ValueError("warning_threshold must not exceed attainment_goal")
        return self


class ApplicationSignalsSpec(ImmutableSchema):
    """Host/deployment intent for CloudWatch Application Signals."""

    enabled: bool
    discovery_mode: ServiceDiscoveryMode = ServiceDiscoveryMode.MANUAL
    service_map_enabled: bool = True
    runtime_metrics_enabled: bool = True
    trace_correlation_enabled: bool = True
    slo_specs: tuple[ServiceLevelObjectiveSpec, ...] = ()

    @model_validator(mode="after")
    def _validate_enabled_state(self) -> ApplicationSignalsSpec:
        ids = [objective.objective_id for objective in self.slo_specs]
        if len(ids) != len(set(ids)):
            raise ValueError("Application Signals objective_id values must be unique")
        if not self.enabled and (
            self.service_map_enabled
            or self.runtime_metrics_enabled
            or self.trace_correlation_enabled
            or self.slo_specs
        ):
            raise ValueError("disabled Application Signals cannot enable dependent capabilities")
        return self
