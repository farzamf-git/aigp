"""FinOps pricing, budget reservations and enforcement, shared-cost allocation and usage sinks."""

from __future__ import annotations

import json
from concurrent.futures import ThreadPoolExecutor
from decimal import Decimal

from agentic_harness.governance.finops import (
    AllocationContext,
    BudgetAction,
    BudgetGuard,
    BudgetLimit,
    BudgetPolicy,
    BudgetWindow,
    CostEstimator,
    EnforcementMode,
    FirehoseUsageSink,
    InMemoryBudgetLedger,
    PricingStatus,
    RateCardLine,
    RateCardSnapshot,
    SharedAllocationRule,
    StaticRateCardProvider,
    UsageKind,
    allocate_shared_cost,
    allocation_from_identity,
    bedrock_request_metadata,
    usage_event,
)
from agentic_harness_testing.aws_shapes import shaped


def _allocation() -> AllocationContext:
    return AllocationContext(
        application="example-agent",
        environment="test",
        use_case="consumer-processing",
        workflow_ref="workflow:test",
    )


def _estimator() -> CostEstimator:
    return CostEstimator(
        StaticRateCardProvider(
            RateCardSnapshot(
                version="test-rates@v1",
                lines=(
                    RateCardLine(
                        service="amazon-bedrock",
                        operation="converse",
                        unit="input_tokens",
                        price_per_unit=Decimal("0.003"),
                        unit_size=Decimal("1000"),
                    ),
                    RateCardLine(
                        service="amazon-bedrock",
                        operation="converse",
                        unit="output_tokens",
                        price_per_unit=Decimal("0.015"),
                        unit_size=Decimal("1000"),
                    ),
                ),
            )
        )
    )


def _policy(
    *,
    mode: EnforcementMode = EnforcementMode.ENFORCE,
    workflow_limit: str = "2",
) -> BudgetPolicy:
    return BudgetPolicy(
        ref="consumer-finops@v1",
        mode=mode,
        single_request_limit=Decimal("10"),
        limits=(
            BudgetLimit(
                window=BudgetWindow.WORKFLOW,
                amount=Decimal(workflow_limit),
            ),
        ),
        unknown_rate_reserve=Decimal("1"),
    )


def test_decimal_pricing_is_exact_and_unknown_units_are_explicit() -> None:
    priced = _estimator().estimate(
        service="amazon-bedrock",
        operation="converse",
        quantities={"input_tokens": 1000, "output_tokens": 200},
    )
    assert priced.amount == Decimal("0.006")
    assert priced.pricing_status is PricingStatus.PRICED

    partial = _estimator().estimate(
        service="amazon-bedrock",
        operation="converse",
        quantities={"input_tokens": 1000, "reasoning_tokens": 500},
    )
    assert partial.amount == Decimal("0.003")
    assert partial.pricing_status is PricingStatus.PARTIAL
    assert partial.unpriced_units == ("reasoning_tokens",)


def test_budget_guard_reserves_reconciles_and_denies_aggregate_overspend() -> None:
    ledger = InMemoryBudgetLedger()
    guard = BudgetGuard(ledger)
    estimate = _estimator().estimate(
        service="amazon-bedrock",
        operation="converse",
        quantities={"input_tokens": 500_000, "output_tokens": 0},
    )

    first = guard.reserve(
        estimate=estimate,
        allocation=_allocation(),
        policy=_policy(),
    )
    assert first.allowed is True
    assert first.action is BudgetAction.OWNER_ALERT
    assert first.reservation is not None

    event = usage_event(
        estimator=_estimator(),
        allocation=_allocation(),
        kind=UsageKind.MODEL,
        service="amazon-bedrock",
        operation="converse",
        quantities={"input_tokens": 400_000, "output_tokens": 0},
    )
    guard.commit(first.reservation, event)
    snapshot = ledger.snapshots(first.reservation)[0]
    assert snapshot.reserved == 0
    assert snapshot.spent == Decimal("1.2")

    second = guard.reserve(
        estimate=estimate,
        allocation=_allocation(),
        policy=_policy(),
    )
    assert second.allowed is False
    assert second.action is BudgetAction.DENY
    assert second.reservation is None


def test_related_reservations_release_atomically_and_idempotently() -> None:
    ledger = InMemoryBudgetLedger()
    guard = BudgetGuard(ledger)
    estimate = _estimator().estimate(
        service="amazon-bedrock",
        operation="converse",
        quantities={"input_tokens": 10_000},
    )
    first = guard.reserve(
        estimate=estimate,
        allocation=_allocation(),
        policy=_policy(),
    ).reservation
    second = guard.reserve(
        estimate=estimate,
        allocation=_allocation(),
        policy=_policy(),
    ).reservation
    assert first is not None and second is not None

    released = guard.release_many((first, second))
    assert {item.status.value for item in released} == {"released"}
    assert ledger.snapshots(first)[0].reserved == 0
    assert guard.release_many((first, second)) == released
    assert ledger.snapshots(first)[0].reserved == 0


def test_observe_mode_records_would_deny_without_blocking() -> None:
    estimate = _estimator().estimate(
        service="amazon-bedrock",
        operation="converse",
        quantities={"input_tokens": 500_000},
    )
    decision = BudgetGuard(InMemoryBudgetLedger()).reserve(
        estimate=estimate,
        allocation=_allocation(),
        policy=_policy(mode=EnforcementMode.OBSERVE, workflow_limit="1"),
    )
    assert decision.allowed is True
    assert decision.enforced is False
    assert decision.action is BudgetAction.DENY
    assert decision.reservation is not None


def test_concurrent_reservations_cannot_exceed_the_window() -> None:
    ledger = InMemoryBudgetLedger()
    guard = BudgetGuard(ledger)
    estimate = _estimator().estimate(
        service="amazon-bedrock",
        operation="converse",
        quantities={"input_tokens": 100_000},
    )
    policy = _policy(workflow_limit="1")

    with ThreadPoolExecutor(max_workers=10) as pool:
        decisions = list(
            pool.map(
                lambda _index: guard.reserve(
                    estimate=estimate,
                    allocation=_allocation(),
                    policy=policy,
                ),
                range(10),
            )
        )

    allowed = [decision for decision in decisions if decision.allowed]
    assert len(allowed) == 3
    assert all(decision.reservation is not None for decision in allowed)


def test_shared_allocation_conserves_the_source_amount() -> None:
    result = allocate_shared_cost(
        Decimal("10"),
        SharedAllocationRule(
            ref="gateway-requests@v1",
            weights={"agent-a": Decimal("1"), "agent-b": Decimal("2")},
        ),
    )
    assert sum(result.allocations.values(), Decimal("0")) == Decimal("10")
    assert result.remainder_owner == "agent-a"


def test_identity_adapter_pseudonymizes_sensitive_references_and_bounds_metadata() -> None:
    identity = {
        "principal": {"tenant_id": "tenant-a", "subject_key": "user-123"},
        "agent": {"agent_id": "supervisor"},
        "workload": {"workload_id": "runtime-a"},
        "job": {"job_id": "job-123"},
    }
    allocation = allocation_from_identity(
        identity,
        secret=b"s" * 32,
        application="example-agent",
        environment="test",
        use_case="consumer-processing",
        policy_ref="policy@v1",
    )
    assert allocation.principal_ref.startswith("hmac-sha256:")
    assert allocation.workflow_ref.startswith("hmac-sha256:")
    assert "user-123" not in allocation.principal_ref
    assert "job-123" not in allocation.workflow_ref

    metadata = bedrock_request_metadata(allocation, phase="extraction")
    assert len(metadata) <= 5
    assert metadata["application"] == "example-agent"
    assert "principal" not in metadata


def test_firehose_sink_preserves_decimal_as_json_string() -> None:
    @shaped("firehose")
    class Client:
        def __init__(self) -> None:
            self.request = None

        def put_record(self, **kwargs):
            self.request = kwargs

    client = Client()
    sink = FirehoseUsageSink("usage-stream", client=client)
    event = usage_event(
        estimator=_estimator(),
        allocation=_allocation(),
        kind=UsageKind.MODEL,
        service="amazon-bedrock",
        operation="converse",
        quantities={"input_tokens": 1000},
    )
    sink.append(event)

    assert client.request["DeliveryStreamName"] == "usage-stream"
    payload = json.loads(client.request["Record"]["Data"])
    assert payload["estimate"]["amount"] == "0.003"
    assert payload["quantities"]["input_tokens"] == "1000"


def test_partial_actual_usage_never_reconciles_below_the_conservative_reserve() -> None:
    from agentic_harness.governance.finops import CostEstimate, usage_event

    event = usage_event(
        estimator=_estimator(),
        allocation=_allocation(),
        kind=UsageKind.MODEL,
        service="amazon-bedrock",
        operation="converse",
        quantities={"input_tokens": 1000, "reasoning_tokens": 10},
        fallback_estimate=CostEstimate(
            amount=Decimal("1"),
            currency="USD",
            pricing_status=PricingStatus.UNPRICED,
            rate_card_version="test-rates@v1",
        ),
    )

    assert event.estimate.pricing_status is PricingStatus.PARTIAL
    assert event.estimate.amount == Decimal("1")
    assert event.estimate.unpriced_units == ("reasoning_tokens",)
