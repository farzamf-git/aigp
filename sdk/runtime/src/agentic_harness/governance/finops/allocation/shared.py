"""Deterministic policy for allocating one shared cost across owners."""

from __future__ import annotations

from decimal import ROUND_DOWN, Decimal

from agentic_harness.governance.finops.contracts.models import (
    AllocationResult,
    SharedAllocationRule,
)


def allocate_shared_cost(
    total: Decimal | str,
    rule: SharedAllocationRule,
    *,
    quantum: Decimal = Decimal("0.000001"),
) -> AllocationResult:
    """Split a shared amount and assign the rounding remainder deterministically."""

    amount = Decimal(str(total))
    if amount < 0 or not amount.is_finite():
        raise ValueError("shared total must be finite and non-negative")
    if quantum <= 0 or not quantum.is_finite():
        raise ValueError("allocation quantum must be finite and positive")
    total_weight = sum(rule.weights.values(), Decimal("0"))
    owners = sorted(rule.weights)
    allocations: dict[str, Decimal] = {}
    allocated = Decimal("0")
    for owner in owners:
        share = (amount * rule.weights[owner] / total_weight).quantize(
            quantum,
            rounding=ROUND_DOWN,
        )
        allocations[owner] = share
        allocated += share
    remainder_owner = owners[0]
    allocations[remainder_owner] += amount - allocated
    if sum(allocations.values(), Decimal("0")) != amount:
        raise AssertionError("shared-cost allocation must conserve the input amount")
    return AllocationResult(
        rule_ref=rule.ref,
        total=amount,
        allocations=allocations,
        remainder_owner=remainder_owner,
    )
