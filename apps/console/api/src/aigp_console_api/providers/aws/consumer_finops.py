"""Scoped authoritative cost projections; modeled usage is never an invoice."""

from __future__ import annotations

from aigp_console_api.enterprise_insights_contracts import (
    EnterpriseBudget,
    FinOpsEvidence,
    LedgerCostObservation,
)
from aigp_console_api.providers.aws.consumer_projection import (
    BudgetPayload,
    ConsumerProjectionReader,
    CostPayload,
)


class ConsumerFinOpsProvider:
    def __init__(self, reader):
        self.reader = reader

    def query(self, *, application_ref, environment, limit=250):
        rows, truncated = self.reader.query(
            application_ref=application_ref, environment=environment, limit=limit
        )
        items = tuple(LedgerCostObservation(
            observation_ref=row.event_ref, resource_ref=row.resource_ref,
            application_ref=application_ref, environment=environment,
            kind=row.payload.kind, amount=row.payload.amount, currency=row.payload.currency,
            window_start=row.payload.window_start, window_end=row.payload.window_end,
            source=row.source, observed_at=row.observed_at, expires_at=row.expires_at,
            status="fresh" if row.expires_at > self.reader.now() else "stale",
            coverage="partial" if truncated else "complete", price_version=row.payload.price_version,
            attribution_rule_ref=row.payload.attribution_rule_ref,
            release_ref=row.release_ref, ledger_event_ref=row.payload.ledger_event_ref,
            ledger_ref=row.payload.ledger_ref, billing_class=row.billing_class,
            evidence_class=row.evidence_class,
        ) for row in rows if isinstance(row.payload, CostPayload))
        latest_budgets = {}
        for row in rows:
            if isinstance(row.payload, BudgetPayload):
                previous = latest_budgets.setdefault(row.payload.budget_ref, row)
                left, right = previous.payload, row.payload
                if (left.scope, left.period, left.currency) != (right.scope, right.period, right.currency):
                    raise ValueError("One budget identity cannot change currency, scope or period")
                if left.ledger_ref is not None and right.ledger_ref is not None and left.ledger_ref != right.ledger_ref:
                    raise ValueError("One budget identity cannot change its authoritative ledger")
                if previous.observed_at == row.observed_at and left != right:
                    raise ValueError("One budget observation time cannot have conflicting snapshots")
                if left.counter_ref is not None and left.counter_ref == right.counter_ref and (
                    (left.window_start, left.window_end) == (right.window_start, right.window_end)
                ):
                    if left.counter_version < right.counter_version:
                        raise ValueError("A newer budget observation cannot regress its counter version")
                    if left.counter_version == right.counter_version and (
                        left.limit, left.reserved, left.usage, left.committed_balance, left.remaining_balance
                    ) != (
                        right.limit, right.reserved, right.usage, right.committed_balance, right.remaining_balance
                    ):
                        raise ValueError("One budget counter version cannot contain conflicting balances")
        budgets = tuple(EnterpriseBudget(
            **row.payload.model_dump(), application_ref=application_ref, environment=environment,
            status="observed" if row.expires_at > self.reader.now() else "stale", source=row.source,
            observed_at=row.observed_at, expires_at=row.expires_at,
            evidence_class=row.evidence_class, billing_class=row.billing_class, release_ref=row.release_ref,
            reason="Authoritative application ledger budget snapshot; supported action is explicitly reported by its owner.",
        ) for row in latest_budgets.values())
        return FinOpsEvidence(
            application_ref=application_ref, environment=environment, items=items, budgets=budgets,
            source="aws:approved-consumer-projection", truncated=truncated,
        )


def factory():
    from aigp_console_api.providers.aws.platform_onboarding import load_configuration
    configuration = load_configuration()
    return ConsumerFinOpsProvider(ConsumerProjectionReader(
        configuration.consumer_projection_bindings,
        retention_seconds=configuration.consumer_observation_retention_seconds,
    ))
