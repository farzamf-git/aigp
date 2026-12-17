"""FinOps-owned reusable configuration profile."""

from __future__ import annotations

from datetime import date
from decimal import Decimal
from typing import Any

from pydantic import Field, model_validator

from agentic_harness.shared.config.base import ConfigModel


class BaseFinOpsConfig(ConfigModel):
    """Portable cost attribution, budget, and durable usage selectors."""

    enabled: bool = False
    enforcement_mode: str = Field(default="observe", pattern="^(observe|warn|enforce)$")
    ledger_backend: str = Field(default="memory", pattern="^(memory|dynamodb)$")
    usage_sink: str = Field(default="memory", pattern="^(memory|firehose|outbox)$")
    budget_table_name: str | None = None
    usage_firehose_name: str | None = None
    hmac_secret_id: str | None = None
    application: str = "agentic-application"
    environment: str = "dev"
    use_case: str = "agentic-workflow"
    cost_center: str | None = None
    business_unit: str | None = None
    required_budget_scopes: list[str] = Field(
        default_factory=lambda: [
            "application",
            "tenant",
            "workload",
            "agent",
            "user",
            "workflow",
        ]
    )
    policy_ref: str = "finops-policy@v1"
    currency: str = Field(default="USD", min_length=3, max_length=3)
    single_request_limit: Decimal = Field(default=Decimal("5"), gt=0)
    workflow_limit: Decimal = Field(default=Decimal("50"), gt=0)
    daily_limit: Decimal = Field(default=Decimal("500"), gt=0)
    monthly_limit: Decimal = Field(default=Decimal("10000"), gt=0)
    budget_limits: list[dict[str, str]] = Field(default_factory=list)
    notify_ratio: Decimal = Field(default=Decimal("0.50"), ge=0, le=1)
    owner_alert_ratio: Decimal = Field(default=Decimal("0.70"), ge=0, le=1)
    degrade_ratio: Decimal = Field(default=Decimal("0.85"), ge=0, le=1)
    unknown_rate_reserve: Decimal = Field(default=Decimal("1"), gt=0)
    rate_card_version: str = "deployment-config@v1"
    rate_card_source: str = "deployment-configuration"
    rate_card_reviewed_on: date | None = None
    rate_card_max_age_days: int = Field(default=31, ge=1, le=366)
    runtime_usage_timeout_seconds: int = Field(default=900, ge=60, le=86400)
    rate_card: list[dict[str, Any]] = Field(default_factory=list)
    rate_card_bucket: str | None = None
    rate_card_key: str | None = None
    rate_card_signing_key_arn: str | None = None
    billing_view_arn: str | None = Field(
        default=None,
        pattern=r"^arn:[^:]+:billing::[0-9]{12}:billingview/.+$",
    )
    bedrock_project_arn: str | None = Field(
        default=None,
        pattern=r"^arn:[^:]+:bedrock-mantle:[^:]+:[0-9]{12}:project/.+$",
    )
    aws_budget_name: str | None = None
    cur_database: str | None = None
    cur_table: str = "cur2_data"
    athena_workgroup: str | None = None
    athena_output_location: str | None = None
    billing_account_id: str | None = None
    bedrock_attribution_resource_ref: str | None = None
    bedrock_attribution_principal_arn: str | None = None
    bedrock_attribution_mode: str = Field(
        default="resource-id+iam-principal",
        pattern="^(resource-id\\+iam-principal|project\\+iam-principal)$",
    )

    @model_validator(mode="after")
    def validate_finops(self) -> BaseFinOpsConfig:
        if not self.notify_ratio <= self.owner_alert_ratio <= self.degrade_ratio:
            raise ValueError("FinOps ratios must be ordered notify <= owner <= degrade")
        valid_scopes = {"application", "tenant", "workload", "agent", "user", "workflow"}
        if invalid := set(self.required_budget_scopes) - valid_scopes:
            raise ValueError(f"unknown FinOps budget scopes: {', '.join(sorted(invalid))}")
        for item in self.budget_limits:
            if set(item) != {"scope", "window", "amount"}:
                raise ValueError(
                    "each hierarchical budget limit requires scope, window, and amount"
                )
            if item["scope"] not in valid_scopes:
                raise ValueError(f"unknown FinOps budget scope: {item['scope']}")
            if item["window"] not in {"workflow", "day", "month"}:
                raise ValueError(f"unknown FinOps budget window: {item['window']}")
            if Decimal(item["amount"]) <= 0:
                raise ValueError("hierarchical budget amounts must be positive")
        signed_fields = (
            self.rate_card_bucket,
            self.rate_card_key,
            self.rate_card_signing_key_arn,
        )
        if any(signed_fields) and not all(signed_fields):
            raise ValueError("signed rate-card configuration requires bucket, key, and signing key")
        if self.usage_sink == "outbox" and (
            self.ledger_backend != "dynamodb" or not self.budget_table_name
        ):
            raise ValueError("transactional usage outbox requires the DynamoDB budget ledger")
        if self.bedrock_attribution_mode == "resource-id+iam-principal" and (
            bool(self.bedrock_attribution_resource_ref)
            != bool(self.bedrock_attribution_principal_arn)
        ):
            raise ValueError("resource-ID Bedrock attribution requires both resource and principal")
        return self


__all__ = ["BaseFinOpsConfig"]
