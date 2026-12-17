"""Declarative AWS telemetry destination models."""

from __future__ import annotations

from enum import StrEnum

from pydantic import Field, field_validator

from agentic_harness.shared.contracts import ImmutableSchema


class AwsTelemetrySignal(StrEnum):
    """Telemetry/evidence signal delivered to an AWS destination."""

    TRACES = "traces"
    LOGS = "logs"
    METRICS = "metrics"
    AUDIT = "audit"


class AwsDestinationKind(StrEnum):
    """AWS destination families understood by deployment adapters."""

    CLOUDWATCH_LOGS = "cloudwatch_logs"
    CLOUDWATCH_TRANSACTION_SEARCH = "cloudwatch_transaction_search"
    CLOUDWATCH_APPLICATION_SIGNALS = "cloudwatch_application_signals"
    CLOUDTRAIL_S3_ATHENA = "cloudtrail_s3_athena"
    AGENTCORE_MANAGED = "agentcore_managed"


class AwsDestinationOwnership(StrEnum):
    """Who owns lifecycle and policy for a destination."""

    APPLICATION = "application"
    AWS_MANAGED = "aws_managed"
    CENTRAL_MONITORING = "central_monitoring"


class AwsDestinationSpec(ImmutableSchema):
    """A reference-only AWS destination declaration.

    Values are logical/config references rather than credentials or clients.
    Deployment code resolves them to concrete resources.
    """

    destination_id: str = Field(pattern=r"^[a-z][a-z0-9_.-]{0,127}$")
    kind: AwsDestinationKind
    signals: frozenset[AwsTelemetrySignal] = Field(min_length=1)
    ownership: AwsDestinationOwnership
    required: bool = True
    region_ref: str | None = Field(default=None, max_length=256)
    account_ref: str | None = Field(default=None, max_length=256)
    resource_ref: str | None = Field(default=None, max_length=512)
    kms_key_ref: str | None = Field(default=None, max_length=512)
    access_role_ref: str | None = Field(default=None, max_length=512)
    tags: dict[str, str] = Field(default_factory=dict)

    @field_validator("tags")
    @classmethod
    def _bound_tags(cls, tags: dict[str, str]) -> dict[str, str]:
        if len(tags) > 50:
            raise ValueError("an AWS destination may declare at most 50 tags")
        normalized: dict[str, str] = {}
        for key, value in tags.items():
            if not key or len(key) > 128:
                raise ValueError("destination tag keys must contain 1-128 characters")
            if len(value) > 256:
                raise ValueError("destination tag values must not exceed 256 characters")
            normalized[key] = value
        return normalized
