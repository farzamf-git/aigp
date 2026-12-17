"""Fleet overrides that deny before any routing claim (EXE-2)."""

from __future__ import annotations

from datetime import UTC, datetime, timedelta
from decimal import Decimal

import pytest
from pydantic import ValidationError

from agentic_harness.control_plane.routing.resilience.fleet import (
    BUDGET_TARGET,
    AvailabilityAction,
    TargetAvailabilityOverride,
    blocking_overrides,
    budget_caps,
)

NOW = datetime(2026, 11, 4, 12, 0, tzinfo=UTC)


def override(action: AvailabilityAction, target: str = "*", scope: str = "scope:a",
             limit: str | None = None) -> TargetAvailabilityOverride:
    cap = action is AvailabilityAction.CAP_BUDGET
    return TargetAvailabilityOverride(
        override_ref="o:" + action, target_ref=BUDGET_TARGET if cap else target, routing_scope=scope, action=action,
        reason_code="pause", expires_at=NOW + timedelta(minutes=5), version=1,
        requested_by_ref="persona:executor", authorization_decision_ref="decision:1",
        created_at=NOW - timedelta(minutes=1), budget_limit_usd=Decimal(limit or "0.000001") if cap else None)


def test_only_active_disable_and_drain_in_scope_block() -> None:
    items = tuple(override(action) for action in AvailabilityAction) + (
        override(AvailabilityAction.DISABLE, scope="scope:b"), override(AvailabilityAction.DISABLE, target="t"))
    found = blocking_overrides(items, routing_scope="scope:a", target_refs=frozenset({"*"}), observed_at=NOW)
    assert {item.action for item in found} == {AvailabilityAction.DISABLE, AvailabilityAction.DRAIN}
    assert all(item.routing_scope == "scope:a" and item.target_ref == "*" for item in found)
    for instant in (NOW - timedelta(minutes=2), NOW + timedelta(minutes=5)):  # before creation, at expiry
        assert not blocking_overrides(items, routing_scope="scope:a", target_refs=frozenset({"*"}),
                                      observed_at=instant)


def test_a_budget_cap_blocks_no_target_and_is_live_only_until_it_expires() -> None:
    items = tuple(override(action) for action in AvailabilityAction)
    assert not blocking_overrides(items, routing_scope="scope:a", target_refs=frozenset({BUDGET_TARGET}),
                                  observed_at=NOW)
    assert [item.action for item in budget_caps(items, routing_scope="scope:a", observed_at=NOW)] == ["cap_budget"]
    assert not budget_caps(items, routing_scope="scope:b", observed_at=NOW)
    assert not budget_caps(items, routing_scope="scope:a", observed_at=NOW + timedelta(minutes=5))
    # Its restore names the same target and record, and carries no limit.
    assert override(AvailabilityAction.RESTORE, target=BUDGET_TARGET).budget_limit_usd is None


@pytest.mark.parametrize("fields", [
    {"action": "cap_budget", "target_ref": BUDGET_TARGET},  # a cap without its limit
    {"action": "disable", "target_ref": "*", "budget_limit_usd": Decimal("1")},  # a limit on another action
    {"action": "cap_budget", "target_ref": "*", "budget_limit_usd": Decimal("1")},  # a cap on the Pause record
    {"action": "disable", "target_ref": BUDGET_TARGET},  # a tool disable on the cap record
    {"action": "cap_budget", "target_ref": BUDGET_TARGET, "budget_limit_usd": Decimal("0")},  # no budget is 0
    {"action": "cap_budget", "target_ref": BUDGET_TARGET, "budget_limit_usd": Decimal("0.0000001")},  # 7 places
])
def test_a_malformed_budget_cap_is_refused(fields) -> None:
    with pytest.raises(ValidationError):
        TargetAvailabilityOverride(**{**override(AvailabilityAction.DISABLE).model_dump(), **fields})
