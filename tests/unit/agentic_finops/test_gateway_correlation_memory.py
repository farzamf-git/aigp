"""Stored recovery evidence must survive mutation of caller-owned snapshots."""

from __future__ import annotations

import copy

import pytest

from agentic_harness.governance.finops.integrations.gateway import (
    InMemoryGatewayCorrelationStore,
)


def document():
    return {
        "request_id": "request:original",
        "metadata": {"scope_ref": "scope:original", "epoch": 7},
        "reservations": [
            {"reservation_id": "reservation:original", "estimate": {"amount": "0.160005"}}
        ],
    }


def corrupt(snapshot):
    snapshot["metadata"]["scope_ref"] = "scope:unrelated"
    snapshot["metadata"]["epoch"] = 8
    snapshot["reservations"][0]["estimate"]["amount"] = "0"
    snapshot["reservations"].append({"reservation_id": "reservation:unrelated"})


def test_original_input_cannot_rewrite_stored_recovery_evidence():
    store = InMemoryGatewayCorrelationStore(clock=lambda: 100)
    original = document()
    expected = copy.deepcopy(original)
    assert store.put_if_absent("request:original", original, ttl_seconds=5)

    corrupt(original)

    stored = store.get("request:original")
    assert stored.document == expected
    assert stored.expires_at == 105


@pytest.mark.parametrize(
    "surface",
    ("read", "settlement", "held-lease", "settled", "expired", "reconciliation"),
)
def test_returned_snapshots_cannot_rewrite_stored_recovery_evidence(surface):
    clock = {"now": 100}
    store = InMemoryGatewayCorrelationStore(clock=lambda: clock["now"])
    expected = document()
    assert store.put_if_absent("request:original", copy.deepcopy(expected), ttl_seconds=5)
    if surface == "read":
        snapshot = store.get("request:original")
    elif surface == "expired":
        clock["now"] = 106
        (snapshot,) = store.expired_unsettled()
    elif surface == "reconciliation":
        clock["now"] = 106
        claim = store.claim_reconciliation("request:original", lease_seconds=5)
        assert claim.acquired
        snapshot = claim.record
    else:
        claim = store.claim_settlement("request:original", lease_seconds=5)
        assert claim.acquired
        if surface == "held-lease":
            held = store.claim_settlement("request:original", lease_seconds=5)
            assert not held.acquired and held.reason == "lease-held"
            snapshot = held.record
        elif surface == "settled":
            snapshot = store.mark_settled(
                "request:original", outcome="unknown", lease_token=claim.lease_token
            )
        else:
            snapshot = claim.record
    original_status = store.get("request:original").status

    corrupt(snapshot.document)

    stored = store.get("request:original")
    assert stored.document == expected
    assert stored.expires_at == 105
    assert stored.status == original_status
