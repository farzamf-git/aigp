"""Provider-neutral infrastructure evidence; never ordinary-traffic acceptance."""

from __future__ import annotations

import math
from typing import Literal

from pydantic import AwareDatetime, Field, model_validator

from agentic_harness.shared.contracts import ImmutableSchema


class MeasuredRuntimeMetric(ImmutableSchema):
    metric: Literal["invocations", "errors", "duration"]
    statistic: Literal["Sum", "p95"]
    unit: Literal["Count", "Milliseconds"]
    window_start: AwareDatetime
    window_end: AwareDatetime
    observed_at: AwareDatetime
    values: tuple[float, ...] = Field(max_length=300)
    timestamps: tuple[AwareDatetime, ...] = Field(max_length=300)
    period_seconds: int = Field(default=300, ge=60, le=3600)
    expected_periods: int = Field(ge=1, le=1440)
    coverage: Literal["complete-provider-window", "partial-provider-window", "unavailable"]
    source: str = Field(min_length=1, max_length=128)

    @model_validator(mode="after")
    def exact_measurement(self):
        expected_statistic, expected_unit = (
            ("p95", "Milliseconds") if self.metric == "duration" else ("Sum", "Count")
        )
        if (self.statistic, self.unit) != (expected_statistic, expected_unit):
            raise ValueError("Runtime metric statistic/unit do not match the measurement")
        if len(self.values) != len(self.timestamps) or any(not math.isfinite(value) or value < 0
                                                        for value in self.values):
            raise ValueError("Runtime metric timestamps/values are invalid")
        if self.window_end <= self.window_start or self.window_end > self.observed_at:
            raise ValueError("Runtime metric window is invalid")
        if any(not self.window_start <= stamp < self.window_end for stamp in self.timestamps):
            raise ValueError("Runtime metric timestamp is outside the authorized window")
        if (len(set(self.timestamps)) != len(self.timestamps)
                or self.expected_periods != (self.window_end - self.window_start).total_seconds() // self.period_seconds
                or self.coverage == "complete-provider-window" and len(self.timestamps) != self.expected_periods):
            raise ValueError("Runtime metric period coverage is inconsistent")
        return self


class RuntimeInfrastructureEvidence(ImmutableSchema):
    binding_ref: str
    application_ref: str
    environment: str
    scope_ref: str
    provider: str
    observed_at: AwareDatetime
    expires_at: AwareDatetime
    infrastructure_status: Literal["ready", "not-ready", "unavailable", "mismatched"]
    configured_version: str | None = None
    observed_code_sha256: str | None = None
    expected_configuration_digest: str
    native_revision_ref: str | None = None
    observation_digest: str
    source: str
    coverage: Literal["infrastructure-and-provider-metrics-only"] = "infrastructure-and-provider-metrics-only"
    ordinary_traffic_verified: Literal[False] = False
    metrics: tuple[MeasuredRuntimeMetric, ...] = ()
    metric_status: Literal["available", "unavailable", "partial"] = "unavailable"
    reason_code: str

    @model_validator(mode="after")
    def current_infrastructure_evidence(self):
        if self.expires_at <= self.observed_at:
            raise ValueError("Runtime observation expiry must advance")
        return self
