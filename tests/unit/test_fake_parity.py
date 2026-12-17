"""F9.1: each in-memory fake keeps attribute and signature parity with its DynamoDB implementation."""

from __future__ import annotations

import importlib.util
from pathlib import Path

import pytest

from agentic_harness.governance.finops.integrations.gateway import dynamodb as correlation_dynamodb
from agentic_harness.governance.finops.integrations.gateway import memory as correlation_memory
from agentic_harness.governance.finops.providers.aws.dynamodb import DynamoDBBudgetLedger
from agentic_harness.governance.finops.providers.local.ledger import InMemoryBudgetLedger
from agentic_harness.shared.identity.integrations.aws.dynamodb import (
    DynamoDBRunAuthorityStore,
    InMemoryRunAuthorityStore,
)

SPEC = importlib.util.spec_from_file_location("fake_parity", Path(__file__).parents[1] / "fake_parity.py")
parity = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(parity)

# One row per fake: (fake, the real implementation it replaces in tests).
PAIRS = [
    (correlation_memory.InMemoryGatewayCorrelationStore, correlation_dynamodb.DynamoDBGatewayCorrelationStore),
    (correlation_memory.InMemoryCorrelationRecord, correlation_dynamodb.DynamoDBCorrelationRecord),
    (correlation_memory.InMemoryCorrelationClaim, correlation_dynamodb.DynamoDBCorrelationClaim),
    (InMemoryBudgetLedger, DynamoDBBudgetLedger),
    (InMemoryRunAuthorityStore, DynamoDBRunAuthorityStore),
]


# Drift found when this test was added (X-1). Each gap is a fix for the fake's owner; the list
# may only shrink, so a fixed gap fails here until it is removed.
KNOWN_GAPS = {
    "InMemoryGatewayCorrelationStore": [
        "InMemoryGatewayCorrelationStore lacks due_for_reconciliation",
        "InMemoryGatewayCorrelationStore.get['request_id'] differs from "
        "DynamoDBGatewayCorrelationStore.get['request_id', 'consistent']",
    ],
    "InMemoryCorrelationRecord": ["InMemoryCorrelationRecord lacks settled_at"],
    "InMemoryBudgetLedger": [
        "InMemoryBudgetLedger lacks commit_with_usage",
        "InMemoryBudgetLedger lacks enqueue_usage",
        "InMemoryBudgetLedger.reconcile_runtime_session['resource_arn', 'session_id', 'actual_amount', "
        "'observed_at', 'observation_ref'] differs from DynamoDBBudgetLedger.reconcile_runtime_session["
        "'resource_arn', 'session_id', 'actual_amount', 'observed_at', 'observation_ref', 'usage_event']",
    ],
}


@pytest.mark.finding("F9.1")
@pytest.mark.parametrize(("fake", "real"), PAIRS, ids=lambda cls: cls.__name__)
def test_fake_has_the_real_public_surface(fake, real):
    assert parity.parity_gaps(fake, real) == KNOWN_GAPS.get(fake.__name__, [])


def test_parity_helper_reports_missing_and_changed_members():
    class Real:
        def put(self, key, value): ...
        def get(self, key): ...

    class Fake:
        def put(self, key): ...

    assert parity.parity_gaps(Fake, Real) == [
        "Fake lacks get",
        "Fake.put['key'] differs from Real.put['key', 'value']",
    ]
