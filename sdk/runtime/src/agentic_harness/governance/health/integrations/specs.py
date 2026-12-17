"""Portable AWS materialization specs consumed by Deployment/Observability/CD."""

from __future__ import annotations

import re

from pydantic import Field, field_validator, model_validator

from agentic_harness.shared.contracts import ImmutableSchema

_OAM_SINK_ARN = re.compile(
    r"^arn:(?:aws|aws-us-gov|aws-cn):oam:"
    r"(?P<region>[a-z0-9-]+):(?P<account>[0-9]{12}):sink/(?P<sink_id>[^/]+)$"
)
_STANDARD_CLOUDWATCH_STATISTICS = frozenset({"SampleCount", "Average", "Sum", "Minimum", "Maximum"})
_PERCENTILE_STATISTIC = re.compile(
    r"^p(?P<value>(?:100(?:\.0{1,2})?)|(?:[0-9]{1,2}(?:\.[0-9]{1,2})?))$"
)


class HealthAlarmSpec(ImmutableSchema):
    alarm_id: str = Field(pattern=r"^[a-z][a-z0-9_.-]{0,127}$")
    component_ref: str = Field(min_length=1, max_length=256)
    facet: str = Field(min_length=1, max_length=64)
    periods: int = Field(default=3, ge=1, le=10)
    datapoints_to_alarm: int = Field(default=2, ge=1, le=10)
    missing_data: str = Field(default="breaching", pattern=r"^(breaching|missing)$")

    @model_validator(mode="after")
    def validate_m_of_n(self) -> HealthAlarmSpec:
        if self.datapoints_to_alarm > self.periods:
            raise ValueError("datapoints_to_alarm must not exceed periods")
        return self


class HealthSloSpec(ImmutableSchema):
    objective_id: str = Field(pattern=r"^[a-z][a-z0-9_.-]{0,127}$")
    service_ref: str = Field(min_length=1, max_length=256)
    service_environment: str = Field(default="default", min_length=1, max_length=256)
    operation: str | None = Field(default=None, max_length=256)
    indicator: str = Field(pattern=r"^(availability|latency)$")
    attainment_goal: float = Field(default=99.9, gt=0, le=100)
    latency_threshold_ms: int | None = Field(default=None, ge=1)
    statistic: str = Field(default="p99", min_length=1, max_length=20)
    period_seconds: int = Field(default=60, ge=60, le=900)

    @field_validator("statistic")
    @classmethod
    def validate_statistic(cls, value: str) -> str:
        if value in _STANDARD_CLOUDWATCH_STATISTICS:
            return value
        match = _PERCENTILE_STATISTIC.fullmatch(value)
        if match is None or not 0 <= float(match.group("value")) <= 100:
            raise ValueError(
                "statistic must be a standard CloudWatch statistic or p0-p100 percentile"
            )
        return value

    @model_validator(mode="after")
    def validate_indicator(self) -> HealthSloSpec:
        if self.indicator == "latency" and self.latency_threshold_ms is None:
            raise ValueError("latency health SLOs require latency_threshold_ms")
        if self.indicator == "availability" and self.latency_threshold_ms is not None:
            raise ValueError("availability health SLOs cannot set latency_threshold_ms")
        return self


class SyntheticProbeSpec(ImmutableSchema):
    probe_id: str = Field(pattern=r"^[a-z][a-z0-9-]{0,63}$")
    endpoint_ref: str = Field(min_length=1, max_length=512)
    schedule_minutes: int = Field(default=5, ge=1, le=60)
    vpc_required: bool = True
    side_effect_free: bool = True
    expected_statuses: tuple[int, ...] = (200,)

    @field_validator("expected_statuses")
    @classmethod
    def validate_statuses(cls, value: tuple[int, ...]) -> tuple[int, ...]:
        if not value or len(value) > 10:
            raise ValueError("synthetic probes require 1-10 expected HTTP statuses")
        if any(status < 100 or status > 599 for status in value):
            raise ValueError("synthetic expected statuses must be valid HTTP codes")
        return value


class Route53FailoverSpec(ImmutableSchema):
    enabled: bool = False
    hosted_zone_id: str | None = Field(default=None, max_length=64)
    record_name: str | None = Field(default=None, max_length=253)

    @model_validator(mode="after")
    def require_dns_ownership(self) -> Route53FailoverSpec:
        if self.enabled and not (self.hosted_zone_id and self.record_name):
            raise ValueError(
                "Route53 health checks require an owned hosted zone and failover record"
            )
        return self


class OamShareSpec(ImmutableSchema):
    enabled: bool = False
    source_account_id: str | None = Field(default=None, pattern=r"^[0-9]{12}$")
    monitoring_account_id: str | None = Field(default=None, pattern=r"^[0-9]{12}$")
    region: str | None = Field(default=None, pattern=r"^[a-z0-9-]+$")
    sink_ref: str | None = Field(default=None, min_length=1, max_length=512)
    label_template: str = "$AccountName"
    metric_namespaces: tuple[str, ...] = ()
    log_group_names: tuple[str, ...] = ()
    tenant_filter_required: bool = True

    @field_validator("metric_namespaces", "log_group_names")
    @classmethod
    def validate_filter_values(cls, value: tuple[str, ...]) -> tuple[str, ...]:
        if len(value) != len(set(value)):
            raise ValueError("OAM filter values must be unique")
        if len(value) > 50:
            raise ValueError("OAM filter values are limited to 50 entries")
        if any(not item or len(item) > 512 for item in value):
            raise ValueError("OAM filter values must contain 1-512 characters")
        if any("'" in item or "\n" in item or "\r" in item for item in value):
            raise ValueError("OAM filter values cannot contain quotes or line breaks")
        return value

    @model_validator(mode="after")
    def require_monitoring_account(self) -> OamShareSpec:
        if self.enabled and not (
            self.source_account_id and self.monitoring_account_id and self.region and self.sink_ref
        ):
            raise ValueError(
                "OAM sharing requires source_account_id, monitoring_account_id, "
                "region, and exact sink_ref"
            )
        if self.sink_ref is not None:
            match = _OAM_SINK_ARN.fullmatch(self.sink_ref)
            if match is None:
                raise ValueError("OAM sink_ref must be an exact regional OAM sink ARN")
            if (
                self.monitoring_account_id is not None
                and match.group("account") != self.monitoring_account_id
            ):
                raise ValueError("OAM sink account must match monitoring_account_id")
            if self.region is not None and match.group("region") != self.region:
                raise ValueError("OAM sink Region must match the source Region")
        if (
            self.enabled
            and self.tenant_filter_required
            and (not self.metric_namespaces or not self.log_group_names)
        ):
            raise ValueError(
                "required OAM filtering needs explicit metric namespaces and log groups"
            )
        return self


class HealthAwsMaterializationSpec(ImmutableSchema):
    alarms: tuple[HealthAlarmSpec, ...] = ()
    composite_alarm_expression: str | None = Field(default=None, max_length=1024)
    slos: tuple[HealthSloSpec, ...] = ()
    synthetics: tuple[SyntheticProbeSpec, ...] = ()
    route53: Route53FailoverSpec = Field(default_factory=Route53FailoverSpec)
    oam: OamShareSpec = Field(default_factory=OamShareSpec)
    cloudtrail_event_names: tuple[str, ...] = ()
