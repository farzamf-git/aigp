"""Contracts for governed online evaluation campaigns."""

from __future__ import annotations

from datetime import datetime
from enum import StrEnum
from typing import Any, Literal

from pydantic import Field, model_validator

from agentic_harness.governance.evaluation.contracts.immutability import (
    DeepImmutableSchema as ImmutableSchema,
)
from agentic_harness.governance.evaluation.contracts.models import BudgetCheck, RunSummary


class CampaignMode(StrEnum):
    """How a live campaign samples eligible traffic."""

    SHADOW = "shadow"
    CANARY = "canary"


class CampaignBatchRef(ImmutableSchema):
    """Exact managed batch and CloudWatch result output for one collection."""

    batch_evaluation_id: str = Field(min_length=1, max_length=256)
    batch_evaluation_arn: str = Field(min_length=1, max_length=2048)
    log_group_name: str | None = Field(default=None, min_length=1)
    log_stream_name: str | None = Field(default=None, min_length=1)
    metrics_namespace: str | None = Field(default=None, min_length=1)
    result_destination: Literal["DEDICATED_LOG_GROUP", "SOURCE_LOG_GROUP"] | None = None

    @model_validator(mode="after")
    def _cloudwatch_stream_is_complete(self) -> CampaignBatchRef:
        if bool(self.log_group_name) != bool(self.log_stream_name):
            raise ValueError("campaign batch CloudWatch output requires both log group and stream")
        return self


class CampaignHandle(ImmutableSchema):
    """Serializable authority and timing checkpoint for one online campaign."""

    config_id: str = Field(min_length=1)
    config_arn: str = Field(min_length=1)
    mode: CampaignMode
    dataset_name: str = Field(min_length=1)
    dataset_version: str = Field(min_length=1)
    started_at: datetime
    session_ids: tuple[str, ...] = ()
    ownership_tags: dict[str, str] = Field(default_factory=dict)
    kms_key_arn: str | None = Field(default=None, min_length=1)
    result_log_group_name: str | None = Field(default=None, min_length=1)
    batch_evaluations: tuple[CampaignBatchRef, ...] = ()

    @model_validator(mode="after")
    def _requires_aware_timestamp_and_owned_tags(self) -> CampaignHandle:
        if self.started_at.tzinfo is None:
            raise ValueError("campaign launch timestamp must be timezone-aware")
        for key in ("project", "environment", "managed-by"):
            if not self.ownership_tags.get(key):
                raise ValueError(f"campaign ownership tags require {key}")
        return self


class CampaignResult(ImmutableSchema):
    """The gated outcome of one online evaluation campaign."""

    config_id: str = Field(min_length=1)
    mode: CampaignMode
    dataset_name: str = Field(min_length=1)
    dataset_version: str = Field(min_length=1)
    summary: RunSummary | None = None
    budget_check: BudgetCheck | None = None
    attributes: dict[str, Any] = Field(default_factory=dict)

    @property
    def passed(self) -> bool:
        """True only when a budget was checked and held."""

        return self.budget_check is not None and self.budget_check.passed


__all__ = [
    "CampaignBatchRef",
    "CampaignHandle",
    "CampaignMode",
    "CampaignResult",
]
