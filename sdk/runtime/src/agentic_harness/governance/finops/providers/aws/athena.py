"""Read-only CUR 2.0 reconciliation through an encrypted Athena workgroup."""

from __future__ import annotations

import re
from collections.abc import Iterator
from decimal import Decimal

from agentic_harness.governance.finops.contracts.models import (
    CurReconciliationQuery,
    CurReconciliationRow,
)
from agentic_harness.governance.finops.integrations.adapters import digest_reference
from agentic_harness.governance.finops.providers.aws.errors import provider_error

_IDENTIFIER = re.compile(r"^[A-Za-z_][A-Za-z0-9_]{0,254}$")


def _identifier(value: str) -> str:
    if not _IDENTIFIER.fullmatch(value):
        raise ValueError(f"unsafe Athena identifier: {value!r}")
    return value


def _literal(value: str) -> str:
    return "'" + value.replace("'", "''") + "'"


def _principal_conditions(principal_arns: tuple[str, ...]) -> str:
    """Match configured IAM roles and the STS sessions that represent them."""

    conditions = []
    for principal in principal_arns:
        conditions.append(f"line_item_iam_principal = {_literal(principal)}")
        parts = principal.split(":", maxsplit=5)
        if len(parts) == 6 and parts[2] == "iam" and parts[5].startswith("role/"):
            role_name = parts[5].rsplit("/", maxsplit=1)[-1]
            assumed_role_prefix = f"arn:{parts[1]}:sts::{parts[4]}:assumed-role/{role_name}/%"
            conditions.append(f"line_item_iam_principal LIKE {_literal(assumed_role_prefix)}")
    return "(" + " OR ".join(conditions) + ")"


def cur2_application_reconciliation_sql(query: CurReconciliationQuery) -> str:
    """Build the invoice-authoritative tagged-application aggregate query.

    CUR has no per-request identifier. The narrowest supported join grain is
    account + Region + day + resource + operation + usage type.
    """

    table = _identifier(query.table)
    # CUR 2.0 normalizes the resource_tags map keys. For a user-defined
    # ``project`` tag the delivered key is ``user_project``. The source-aware
    # optional ``tags`` column instead uses ``resourceTags/project``; this query
    # intentionally targets the stable resource_tags map selected by the export.
    normalized_tag_key = re.sub(
        r"[^a-z0-9]+",
        "_",
        query.application_tag_key.lower(),
    ).strip("_")
    conditions = [
        f"line_item_usage_start_date >= TIMESTAMP {_literal(query.start.isoformat())}",
        f"line_item_usage_start_date < TIMESTAMP {_literal(query.end.isoformat())}",
        "line_item_line_item_type NOT IN ('Credit', 'Refund')",
    ]
    if query.application_tag_value is not None:
        tag_key = _literal(f"user_{normalized_tag_key}")
        conditions.append(f"resource_tags[{tag_key}] = {_literal(query.application_tag_value)}")
    if query.product_codes:
        product_codes = ", ".join(_literal(code) for code in query.product_codes)
        conditions.append(f"line_item_product_code IN ({product_codes})")
    attribution_resource_ref = query.attribution_resource_ref or query.inference_profile_ref
    if attribution_resource_ref:
        conditions.append(f"line_item_resource_id = {_literal(attribution_resource_ref)}")
    if query.attribution_principal_arns:
        conditions.append(_principal_conditions(query.attribution_principal_arns))
    where = "\n  AND ".join(conditions)
    return f"""
SELECT
  CAST(date_trunc('day', line_item_usage_start_date) AS date) AS usage_date,
  line_item_usage_account_id AS usage_account_id,
  COALESCE(NULLIF(product_region_code, ''), 'global') AS region,
  COALESCE(NULLIF(line_item_resource_id, ''), line_item_usage_type) AS resource_ref,
  line_item_usage_type AS usage_type,
  line_item_operation AS operation,
  SUM(line_item_unblended_cost) AS billed_amount,
  SUM(line_item_usage_amount) AS usage_amount,
  MAX(line_item_currency_code) AS currency,
  line_item_iam_principal AS iam_principal
FROM {table}
WHERE {where}
GROUP BY 1, 2, 3, 4, 5, 6, 10
ORDER BY 1, 2, 3, 4, 5, 6, 10
""".strip()


def cur2_bedrock_reconciliation_sql(query: CurReconciliationQuery) -> str:
    """Compatibility alias for the application-wide CUR 2.0 query builder."""

    return cur2_application_reconciliation_sql(query)


class AthenaCur2Adapter:
    """Execute a bounded CUR 2.0 query and normalize exact decimal rows."""

    def __init__(
        self,
        *,
        client=None,
        region_name: str = "us-east-1",
        sleeper=None,
        max_polls: int = 60,
        reference_secret: bytes,
    ) -> None:
        if len(reference_secret) < 32:
            raise ValueError("CUR IAM-principal references require a 32-byte HMAC secret")
        if client is None:
            import boto3

            client = boto3.client("athena", region_name=region_name)
        self._client = client
        self._sleep = sleeper or __import__("time").sleep
        self._max_polls = max_polls
        self._reference_secret = reference_secret

    def _wait(self, execution_id: str) -> None:
        for attempt in range(self._max_polls):
            try:
                execution = self._client.get_query_execution(QueryExecutionId=execution_id)[
                    "QueryExecution"
                ]
            except Exception as error:  # noqa: BLE001 - provider boundary.
                raise provider_error("athena.GetQueryExecution", error) from error
            status = execution["Status"]
            state = status["State"]
            if state == "SUCCEEDED":
                return
            if state in {"FAILED", "CANCELLED"}:
                reason = status.get("StateChangeReason", "no reason supplied")
                raise RuntimeError(f"Athena CUR reconciliation {state.lower()}: {reason}")
            if attempt + 1 < self._max_polls:
                self._sleep(min(5.0, 0.25 * (2 ** min(attempt, 4))))
        raise TimeoutError("Athena CUR reconciliation did not reach a terminal state")

    def _pages(self, execution_id: str) -> Iterator[dict]:
        try:
            paginator = self._client.get_paginator("get_query_results")
            yield from paginator.paginate(
                QueryExecutionId=execution_id,
                PaginationConfig={"PageSize": 1000},
            )
        except Exception as error:  # noqa: BLE001 - translate at provider boundary.
            raise provider_error("athena.GetQueryResults", error) from error

    def reconcile(self, query: CurReconciliationQuery) -> tuple[CurReconciliationRow, ...]:
        try:
            response = self._client.start_query_execution(
                QueryString=cur2_application_reconciliation_sql(query),
                QueryExecutionContext={"Database": _identifier(query.database)},
                ResultConfiguration={
                    "OutputLocation": query.output_location,
                    "ExpectedBucketOwner": query.expected_bucket_owner,
                },
                WorkGroup=query.workgroup,
            )
        except Exception as error:  # noqa: BLE001 - provider boundary.
            raise provider_error("athena.StartQueryExecution", error) from error
        execution_id = response["QueryExecutionId"]
        self._wait(execution_id)
        rows: list[CurReconciliationRow] = []
        header_seen = False
        for page in self._pages(execution_id):
            for raw in page.get("ResultSet", {}).get("Rows", ()):
                values = [cell.get("VarCharValue", "") for cell in raw.get("Data", ())]
                if not header_seen:
                    header_seen = True
                    continue
                if len(values) != 10:
                    raise ValueError("unexpected Athena CUR reconciliation row shape")
                rows.append(
                    CurReconciliationRow(
                        usage_date=values[0],
                        usage_account_id=values[1],
                        region=values[2],
                        resource_ref=values[3],
                        usage_type=values[4],
                        operation=values[5],
                        billed_amount=Decimal(values[6]),
                        usage_amount=Decimal(values[7]),
                        currency=values[8] or "USD",
                        iam_principal_ref=digest_reference(
                            self._reference_secret,
                            "iam-principal",
                            values[9] or None,
                        ),
                    )
                )
        return tuple(rows)


__all__ = [
    "AthenaCur2Adapter",
    "cur2_application_reconciliation_sql",
    "cur2_bedrock_reconciliation_sql",
]
