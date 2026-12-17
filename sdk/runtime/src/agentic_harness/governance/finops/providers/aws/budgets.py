"""AWS Budgets adapter with its required us-east-1 control-plane endpoint."""

from __future__ import annotations

from decimal import Decimal

from agentic_harness.governance.finops.contracts.models import (
    AwsBudgetDefinition,
    AwsBudgetStatus,
)
from agentic_harness.governance.finops.providers.aws.errors import provider_error

_BUDGETS_REGION = "us-east-1"


def _is_not_found(error: BaseException) -> bool:
    response = getattr(error, "response", None)
    details = response.get("Error", {}) if isinstance(response, dict) else {}
    return details.get("Code") == "NotFoundException"


class AwsBudgetsAdapter:
    """Create budgets and safely update only an explicitly owned limit."""

    def __init__(self, *, client=None, region_name: str = _BUDGETS_REGION) -> None:
        if region_name != _BUDGETS_REGION:
            raise ValueError("AWS Budgets API must use us-east-1")
        if client is None:
            import boto3

            client = boto3.client("budgets", region_name=_BUDGETS_REGION)
        client_region = getattr(getattr(client, "meta", None), "region_name", None)
        if client_region and client_region != _BUDGETS_REGION:
            raise ValueError("injected AWS Budgets client must use us-east-1")
        self._client = client

    @staticmethod
    def _definition(definition: AwsBudgetDefinition) -> dict:
        budget = {
            "BudgetName": definition.name,
            "BudgetLimit": {
                "Amount": str(definition.amount),
                "Unit": definition.currency,
            },
            "BudgetType": "COST",
            "TimeUnit": "MONTHLY",
        }
        if definition.billing_view_arn:
            budget["BillingViewArn"] = definition.billing_view_arn
        if definition.cost_filters:
            budget["CostFilters"] = {
                key: list(values) for key, values in definition.cost_filters.items()
            }
        if definition.filter_expression is not None:
            budget["FilterExpression"] = definition.filter_expression
        if definition.metrics:
            budget["Metrics"] = list(definition.metrics)
        return budget

    @staticmethod
    def _scope(existing: dict) -> dict:
        return {
            key: existing[key]
            for key in (
                "BudgetName",
                "CostFilters",
                "CostTypes",
                "TimeUnit",
                "TimePeriod",
                "BudgetType",
                "AutoAdjustData",
                "FilterExpression",
                "Metrics",
                "BillingViewArn",
            )
            if key in existing
        }

    @classmethod
    def _safe_update(cls, existing: dict, definition: AwsBudgetDefinition) -> dict:
        requested = cls._definition(definition)
        for field in ("BillingViewArn", "CostFilters", "FilterExpression", "Metrics"):
            if field in requested and existing.get(field) != requested[field]:
                raise ValueError(
                    f"refusing to change existing AWS Budget {field}; "
                    "scope ownership belongs to deployment"
                )
        update = cls._scope(existing)
        update["BudgetName"] = definition.name
        update["BudgetLimit"] = requested["BudgetLimit"]
        return update

    def ensure_cost_budget(
        self,
        *,
        account_id: str,
        definition: AwsBudgetDefinition,
    ) -> None:
        budget = self._definition(definition)
        try:
            existing = self._client.describe_budget(
                AccountId=account_id,
                BudgetName=definition.name,
                ShowFilterExpression=True,
            )["Budget"]
        except Exception as error:  # noqa: BLE001 - provider exception translation.
            if not _is_not_found(error):
                raise provider_error("budgets.DescribeBudget", error) from error
            try:
                self._client.create_budget(AccountId=account_id, Budget=budget)
            except Exception as create_error:  # noqa: BLE001 - provider boundary.
                raise provider_error("budgets.CreateBudget", create_error) from create_error
            return
        if not definition.allow_limit_update:
            return
        try:
            self._client.update_budget(
                AccountId=account_id,
                NewBudget=self._safe_update(existing, definition),
            )
        except Exception as error:  # noqa: BLE001 - provider exception translation.
            raise provider_error("budgets.UpdateBudget", error) from error

    def budget_status(self, *, account_id: str, name: str) -> AwsBudgetStatus:
        try:
            budget = self._client.describe_budget(
                AccountId=account_id,
                BudgetName=name,
            )["Budget"]
        except Exception as error:  # noqa: BLE001 - provider exception translation.
            raise provider_error("budgets.DescribeBudget", error) from error
        spend = budget.get("CalculatedSpend") or {}
        actual = spend.get("ActualSpend") or {}
        forecast = spend.get("ForecastedSpend")
        health = budget.get("HealthStatus") or {}
        limit = budget["BudgetLimit"]
        return AwsBudgetStatus(
            name=budget["BudgetName"],
            limit=Decimal(str(limit["Amount"])),
            actual=Decimal(str(actual.get("Amount", "0"))),
            forecast=(
                Decimal(str(forecast["Amount"]))
                if isinstance(forecast, dict) and forecast.get("Amount") is not None
                else None
            ),
            currency=str(limit["Unit"]),
            health_status=health.get("Status"),
            health_reason=health.get("StatusReason"),
        )
