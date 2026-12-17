"""Read-only AWS Cost Explorer adapter for deterministic grouped totals."""

from __future__ import annotations

from collections.abc import Iterator
from decimal import Decimal

from agentic_harness.governance.finops.contracts.models import (
    CostGroupTotal,
    CostQuery,
    CostReport,
)
from agentic_harness.governance.finops.providers.aws.errors import provider_error


def _adjustment_filter() -> dict:
    return {
        "Not": {
            "Dimensions": {
                "Key": "RECORD_TYPE",
                "Values": ["Credit", "Refund"],
            }
        }
    }


class CostExplorerAdapter:
    """Normalize Cost Explorer pages without relying on grouped ``Total``."""

    def __init__(
        self,
        *,
        client=None,
        region_name: str = "us-east-1",
        paginator=None,
    ) -> None:
        if client is None:
            import boto3

            client = boto3.client("ce", region_name=region_name)
        self._client = client
        self._paginator = paginator

    def _request(self, query: CostQuery) -> dict:
        request: dict = {
            "TimePeriod": {
                "Start": query.start.isoformat(),
                "End": query.end.isoformat(),
            },
            "Granularity": query.granularity.value,
            "Metrics": [query.metric],
        }
        if query.group_by:
            request["GroupBy"] = [
                {"Type": group.kind.value, "Key": group.key} for group in query.group_by
            ]
        expression = query.filter_expression
        if query.exclude_credits_and_refunds:
            expression = (
                _adjustment_filter()
                if expression is None
                else {"And": [expression, _adjustment_filter()]}
            )
        if expression is not None:
            request["Filter"] = expression
        if query.billing_view_arn:
            request["BillingViewArn"] = query.billing_view_arn
        return request

    def _pages(self, request: dict) -> Iterator[dict]:
        paginator = self._paginator
        if paginator is None and hasattr(self._client, "get_paginator"):
            try:
                paginator = self._client.get_paginator("get_cost_and_usage")
            except Exception as error:  # noqa: BLE001 - translate at provider boundary.
                raise provider_error("ce.GetCostAndUsage", error) from error
        if paginator is not None:
            try:
                yield from paginator.paginate(**request)
            except Exception as error:  # noqa: BLE001 - translate at provider boundary.
                raise provider_error("ce.GetCostAndUsage", error) from error
            return
        next_token: str | None = None
        while True:
            page_request = dict(request)
            if next_token:
                page_request["NextPageToken"] = next_token
            try:
                page = self._client.get_cost_and_usage(**page_request)
            except Exception as error:  # noqa: BLE001 - translate at provider boundary.
                raise provider_error("ce.GetCostAndUsage", error) from error
            yield page
            next_token = page.get("NextPageToken")
            if not next_token:
                return

    def grouped_costs(self, query: CostQuery) -> CostReport:
        """Return every group and compute period totals with exact ``Decimal``."""

        rows: list[CostGroupTotal] = []
        totals: dict[str, Decimal] = {}
        unit: str | None = None
        estimated = False
        for page in self._pages(self._request(query)):
            for period in page.get("ResultsByTime", ()):
                time_period = period["TimePeriod"]
                period_key = str(time_period["Start"])
                estimated = estimated or bool(period.get("Estimated", False))
                groups = period.get("Groups") or ()
                values = groups or ({"Keys": (), "Metrics": period.get("Total", {})},)
                for group in values:
                    metric = group.get("Metrics", {}).get(query.metric)
                    if metric is None:
                        continue
                    amount = Decimal(str(metric["Amount"]))
                    if not amount.is_finite():
                        raise ValueError("Cost Explorer returned a non-finite amount")
                    metric_unit = str(metric["Unit"])
                    if unit is not None and metric_unit != unit:
                        raise ValueError("Cost Explorer returned mixed units")
                    unit = metric_unit
                    rows.append(
                        CostGroupTotal(
                            period_start=time_period["Start"],
                            period_end=time_period["End"],
                            keys=tuple(str(value) for value in group.get("Keys", ())),
                            amount=amount,
                            unit=metric_unit,
                        )
                    )
                    totals[period_key] = totals.get(period_key, Decimal("0")) + amount
        return CostReport(
            query=query,
            rows=tuple(rows),
            totals_by_period=totals,
            unit=unit or query.metric,
            estimated=estimated,
        )
