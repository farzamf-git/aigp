"""Deterministic operational-estimate to billed-cost reconciliation."""

from __future__ import annotations

from decimal import Decimal

from agentic_harness.governance.finops.contracts.models import (
    BillingReconciliation,
    CurReconciliationRow,
    InvocationUsageRecord,
    ReconciliationSummary,
    UsageEvent,
)


def reconcile_billed_cost(
    *,
    estimated: Decimal | str,
    billed: Decimal | str,
    currency: str = "USD",
) -> BillingReconciliation:
    """Compare immutable operational estimates with authoritative billed cost."""

    estimate = Decimal(str(estimated))
    actual = Decimal(str(billed))
    if estimate < 0 or actual < 0 or not estimate.is_finite() or not actual.is_finite():
        raise ValueError("reconciliation amounts must be finite and non-negative")
    variance = actual - estimate
    variance_ratio = None if estimate == 0 else variance / estimate
    return BillingReconciliation(
        estimated=estimate,
        billed=actual,
        variance=variance,
        variance_ratio=variance_ratio,
        currency=currency,
    )


def reconcile_usage_sources(
    *,
    local_events: tuple[UsageEvent, ...],
    invocation_records: tuple[InvocationUsageRecord, ...],
    billed_rows: tuple[CurReconciliationRow, ...],
    estimator,
    currency: str = "USD",
) -> ReconciliationSummary:
    """Compare local estimates, AWS invocation logs, and CUR 2.0 dollars.

    Invocation logs are per request; CUR is aggregated. The comparison is
    intentionally totals-based and never fabricates a request-to-CUR join.
    """

    local = sum((event.estimate.amount for event in local_events), Decimal("0"))
    observed = Decimal("0")
    observed_input_tokens = Decimal("0")
    observed_output_tokens = Decimal("0")
    observed_cache_read_input_tokens = Decimal("0")
    observed_cache_write_input_tokens = Decimal("0")
    for record in invocation_records:
        estimate = estimator.estimate(
            service="amazon-bedrock",
            operation=record.operation.lower(),
            resource_ref=record.model_ref,
            quantities={
                "input_tokens": record.input_tokens,
                "output_tokens": record.output_tokens,
                "cache_read_input_tokens": record.cache_read_input_tokens,
                "cache_write_input_tokens": record.cache_write_input_tokens,
            },
        )
        observed += estimate.amount
        observed_input_tokens += record.input_tokens
        observed_output_tokens += record.output_tokens
        observed_cache_read_input_tokens += record.cache_read_input_tokens
        observed_cache_write_input_tokens += record.cache_write_input_tokens
    billed = sum((row.billed_amount for row in billed_rows), Decimal("0"))
    local_refs = {
        event.provider_request_ref for event in local_events if event.provider_request_ref
    }
    observed_refs = {record.invocation_ref for record in invocation_records}
    return ReconciliationSummary(
        local_estimate=local,
        observed_estimate=observed,
        billed_amount=billed,
        estimate_to_observed_variance=observed - local,
        observed_to_billed_variance=billed - observed,
        local_event_count=len(local_events),
        invocation_record_count=len(invocation_records),
        billed_row_count=len(billed_rows),
        matched_invocation_count=len(local_refs & observed_refs),
        missing_local_invocation_refs=tuple(sorted(observed_refs - local_refs)),
        missing_observed_invocation_refs=tuple(sorted(local_refs - observed_refs)),
        observed_input_tokens=observed_input_tokens,
        observed_output_tokens=observed_output_tokens,
        observed_cache_read_input_tokens=observed_cache_read_input_tokens,
        observed_cache_write_input_tokens=observed_cache_write_input_tokens,
        currency=currency,
    )
