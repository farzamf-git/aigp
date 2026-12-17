"""CloudWatch Logs group specifications without provisioning behavior."""

from __future__ import annotations

from enum import IntEnum, StrEnum

from pydantic import Field, field_validator, model_validator

from agentic_harness.shared.contracts import ImmutableSchema


class LogGroupClass(StrEnum):
    """CloudWatch Logs storage classes represented by the specification."""

    STANDARD = "STANDARD"
    INFREQUENT_ACCESS = "INFREQUENT_ACCESS"
    DELIVERY = "DELIVERY"


class LogGroupOwnership(StrEnum):
    """Lifecycle owner for a log group."""

    APPLICATION = "application"
    AWS_MANAGED = "aws_managed"


class LogGroupRole(StrEnum):
    """Portable purpose labels used by query and access-policy adapters."""

    APPLICATION = "application"
    SECURITY_EVENTS = "security_events"
    AUDIT_DELIVERY = "audit_delivery"
    EVALUATION = "evaluation"
    DELIVERY = "delivery"
    SPANS = "spans"
    AGENTCORE_RUNTIME = "agentcore_runtime"
    AGENTCORE_GATEWAY = "agentcore_gateway"
    AGENTCORE_MEMORY = "agentcore_memory"


class LogRetentionDays(IntEnum):
    """Values accepted by CloudWatch Logs retention policies."""

    ONE = 1
    THREE = 3
    FIVE = 5
    SEVEN = 7
    FOURTEEN = 14
    THIRTY = 30
    SIXTY = 60
    NINETY = 90
    ONE_HUNDRED_TWENTY = 120
    ONE_HUNDRED_FIFTY = 150
    ONE_HUNDRED_EIGHTY = 180
    ONE_YEAR = 365
    FOUR_HUNDRED = 400
    EIGHTEEN_MONTHS = 545
    TWO_YEARS = 731
    THREE_YEARS = 1096
    FIVE_YEARS = 1827
    SIX_YEARS = 2192
    SEVEN_YEARS = 2557
    EIGHT_YEARS = 2922
    NINE_YEARS = 3288
    TEN_YEARS = 3653


class LogGroupSpec(ImmutableSchema):
    """One application-owned or AWS-managed CloudWatch log group."""

    role: LogGroupRole
    name: str = Field(min_length=1, max_length=512)
    ownership: LogGroupOwnership
    log_class: LogGroupClass = LogGroupClass.STANDARD
    retention_days: LogRetentionDays | None = None
    kms_key_ref: str | None = Field(default=None, max_length=512)
    field_indexes: tuple[str, ...] = ()
    data_protection_identifiers: tuple[str, ...] = ()
    deletion_protection: bool = False

    @field_validator("name")
    @classmethod
    def _validate_name(cls, name: str) -> str:
        if name.startswith("arn:"):
            raise ValueError("log group name must not be an ARN")
        if any(character in name for character in (":", "*")):
            raise ValueError("log group name contains a reserved character")
        return name

    @field_validator("field_indexes")
    @classmethod
    def _validate_indexes(cls, indexes: tuple[str, ...]) -> tuple[str, ...]:
        normalized = tuple(dict.fromkeys(index.strip() for index in indexes if index.strip()))
        if len(normalized) > 20:
            raise ValueError("a log group may declare at most 20 field indexes")
        for index in normalized:
            if len(index) > 128:
                raise ValueError("field index names must not exceed 128 characters")
        return normalized

    @field_validator("data_protection_identifiers")
    @classmethod
    def _validate_data_identifiers(cls, identifiers: tuple[str, ...]) -> tuple[str, ...]:
        normalized = tuple(dict.fromkeys(item.strip() for item in identifiers if item.strip()))
        if len(normalized) > 50:
            raise ValueError("a log group may declare at most 50 data identifiers")
        return normalized

    @model_validator(mode="after")
    def _validate_class_capabilities(self) -> LogGroupSpec:
        if self.ownership is LogGroupOwnership.AWS_MANAGED and self.deletion_protection:
            raise ValueError("application deletion protection cannot own an AWS-managed group")
        if self.log_class is not LogGroupClass.STANDARD and self.field_indexes:
            raise ValueError("field indexes require the Standard log class")
        if self.log_class is LogGroupClass.DELIVERY and self.retention_days not in {
            None,
            LogRetentionDays.ONE,
        }:
            raise ValueError("Delivery-class log groups support at most one day retention")
        return self
