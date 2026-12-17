"""Owner balances cannot manufacture metered usage or a zero liability."""
from copy import deepcopy
from datetime import timedelta
from decimal import Decimal

import pytest

from apps.console.api.tests.test_approved_consumer_projection import (
    NOW,
    NativeQuery,
    event,
    native,
    reader,
)
from aigp_console_api.enterprise_insights_contracts import EnterpriseBudget
from aigp_console_api.providers.aws.consumer_finops import ConsumerFinOpsProvider
from aigp_console_api.providers.aws.consumer_projection import BudgetPayload


def payload(**changes):
    value = dict(budget_ref="budget:day", scope="application", period="day", currency="USD",
        limit="1", reserved="0", usage="0.160005", supported_actions=["reject"], configured_action="reject",
        committed_balance="0.160005", remaining_balance="0.839995", uncertain_liability="0.160005",
        priced_usage_estimate=None, ledger_ref="ledger:approved", evidence_refs=["reservation:unknown"],
        window_start=(NOW - timedelta(hours=1)).isoformat(), window_end=(NOW + timedelta(hours=23)).isoformat())
    value.update(changes)
    return value


def budget_event(number=1, **changes):
    row = event(event_type="health", number=number)
    row["event_type"] = "budget"
    row["payload"] = payload(**changes)
    return row


def test_unknown_commitment_projects_balance_without_any_priced_usage_event():
    source = NativeQuery([{"Items": [native(budget_event())]}])
    result = ConsumerFinOpsProvider(reader(source)).query(application_ref="application:first",
        environment="environment:test")
    assert not result.items
    row, = result.budgets
    assert row.committed_balance == row.usage == row.uncertain_liability == Decimal("0.160005")
    assert row.remaining_balance == Decimal("0.839995")
    assert row.priced_usage_estimate is None
    assert row.source == "ledger:approved" and row.ledger_ref == "ledger:approved"
    assert row.evidence_refs == ("reservation:unknown",)
    assert row.evidence_class == "provider-live" and row.billing_class == "application-usage"
    assert row.release_ref == "release:approved"
    assert row.observed_at == NOW and row.status == "observed"


@pytest.mark.parametrize("changes", [
    {"remaining_balance": "0.9"}, {"usage": "0.1"}, {"uncertain_liability": "0.17"},
    {"priced_usage_estimate": "0.01"}, {"ledger_ref": None}, {"evidence_refs": []},
    {"evidence_refs": ["same", "same"]}, {"window_start": None},
    {"window_end": (NOW - timedelta(hours=2)).isoformat()},
    {"committed_balance": None}, {"reserved": None}, {"uncertain_liability": "-1"},
])
def test_inconsistent_or_unproved_balances_fail_closed(changes):
    with pytest.raises(ValueError):
        BudgetPayload.model_validate(payload(**changes))


def test_legacy_budget_bytes_do_not_gain_null_optional_details():
    old = dict(budget_ref="budget:legacy", scope="application", period="day", currency="USD",
        limit="1", reserved="0", usage="0.160005", supported_actions=["reject"], configured_action="reject")
    assert BudgetPayload.model_validate(old).model_dump(mode="json") == old
    row = EnterpriseBudget(**old, application_ref="application:first", environment="environment:test",
        source="ledger:approved", status="observed", reason="Legacy balance",
        observed_at=NOW, expires_at=NOW + timedelta(seconds=120))
    assert row.uncertain_liability is None and row.remaining_balance is None


def test_unknown_split_is_not_inferred_from_committed_amount():
    row = BudgetPayload.model_validate(payload(uncertain_liability=None))
    assert row.committed_balance == Decimal("0.160005")
    assert row.uncertain_liability is None and row.priced_usage_estimate is None


def test_priced_estimate_and_liability_are_subsets_not_double_counted():
    row = BudgetPayload.model_validate(payload(usage="0.260005", committed_balance="0.260005",
        remaining_balance="0.739995", priced_usage_estimate="0.1"))
    assert row.committed_balance == row.uncertain_liability + row.priced_usage_estimate


def test_current_snapshot_keeps_original_freshness_and_scope():
    latest = budget_event()
    latest["observed_at"] = (NOW - timedelta(minutes=10)).isoformat()
    latest["expires_at"] = (NOW - timedelta(minutes=8)).isoformat()
    previous = deepcopy(latest)
    previous["event_ref"] = "event:previous"
    previous["observed_at"] = (NOW - timedelta(minutes=15)).isoformat()
    previous["expires_at"] = (NOW - timedelta(minutes=13)).isoformat()
    previous["payload"].update(usage="0.1", committed_balance="0.1",
        remaining_balance="0.9", uncertain_liability="0.1")
    source = NativeQuery([{"Items": [native(previous), native(latest)]}])
    result = ConsumerFinOpsProvider(reader(source)).query(application_ref="application-environment:first-test",
        environment="environment:test")
    row, = result.budgets
    assert row.status == "stale" and row.application_ref == "application-environment:first-test"
    assert row.committed_balance == Decimal("0.160005")
    assert row.observed_at.isoformat() == latest["observed_at"]


def test_configured_intent_cannot_claim_observed_details():
    with pytest.raises(ValueError, match="Configured budget intent"):
        EnterpriseBudget(**payload(), application_ref="application:first", source="config:reviewed",
            status="configured-only", reason="Configured intent")


def test_over_limit_observation_has_zero_remaining_only_when_owner_proves_it():
    row = BudgetPayload.model_validate(payload(limit="0.1", remaining_balance="0"))
    assert row.remaining_balance == 0 and row.committed_balance > row.limit


@pytest.mark.parametrize("changes", [{"counter_ref": "counter:one"}, {"counter_version": 1},
    {"counter_ref": "counter:one", "counter_version": True},
    {"counter_ref": "counter:one", "counter_version": Decimal("1.5")},
    {"counter_ref": "counter:one", "counter_version": "1"}])
def test_counter_provenance_is_paired_and_exact_integer(changes):
    with pytest.raises(ValueError):
        BudgetPayload.model_validate(payload(**changes))


@pytest.mark.parametrize("changes", [{"currency": "EUR"}, {"scope": "agent"}, {"period": "month"},
    {"ledger_ref": "ledger:other"}])
def test_budget_identity_cannot_mix_accounting_coordinates(changes):
    latest = budget_event()
    previous = deepcopy(latest)
    previous["event_ref"] = "event:old"
    previous["observed_at"] = (NOW - timedelta(seconds=1)).isoformat()
    previous["payload"].update(changes)
    with pytest.raises(ValueError):
        ConsumerFinOpsProvider(reader(NativeQuery([{"Items": [native(previous), native(latest)]}]))).query(
            application_ref="application:first", environment="environment:test")


@pytest.mark.parametrize("latest_version", [1, 2])
def test_counter_version_cannot_regress_or_change_same_version_balance(latest_version):
    latest = budget_event(counter_ref="counter:one", counter_version=latest_version)
    previous = deepcopy(latest)
    previous["event_ref"] = "event:old"
    previous["observed_at"] = (NOW - timedelta(seconds=1)).isoformat()
    previous["payload"].update(counter_version=2, usage="0.1", committed_balance="0.1",
        remaining_balance="0.9", uncertain_liability="0.1")
    with pytest.raises(ValueError, match="counter version"):
        ConsumerFinOpsProvider(reader(NativeQuery([{"Items": [native(latest), native(previous)]}]))).query(
            application_ref="application:first", environment="environment:test")


def test_native_integral_decimal_counter_version_is_preserved():
    row = BudgetPayload.model_validate(payload(counter_ref="counter:one", counter_version=Decimal("17")))
    assert row.counter_version == 17


def test_future_budget_window_does_not_become_current_evidence():
    row = budget_event(window_start=(NOW + timedelta(hours=1)).isoformat())
    with pytest.raises(ValueError, match="window"):
        ConsumerFinOpsProvider(reader(NativeQuery([{"Items": [native(row)]}]))).query(
            application_ref="application:first", environment="environment:test")


def test_four_overlapping_constraints_remain_separate_and_never_become_cost_total():
    rows = []
    for number, (scope, period) in enumerate((("application", "day"), ("application", "month"),
                                             ("agent", "day"), ("agent", "month")), 1):
        rows.append(budget_event(number=number, budget_ref=f"budget:{scope}:{period}", scope=scope, period=period))
    result = ConsumerFinOpsProvider(reader(NativeQuery([{"Items": [native(row) for row in rows]}]))).query(
        application_ref="application:first", environment="environment:test")
    assert len(result.budgets) == 4 and result.items == ()
    assert {row.committed_balance for row in result.budgets} == {Decimal("0.160005")}
    assert {(row.scope, row.period) for row in result.budgets} == {
        ("application", "day"), ("application", "month"), ("agent", "day"), ("agent", "month")}
