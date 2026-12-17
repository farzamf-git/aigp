"""Contract: the in-memory correlation fake makes the same conditional-write decisions as the
DynamoDB store. The fake run is hermetic. The DynamoDB Local run (isolated rung) needs
AIGP_DYNAMODB_LOCAL_ENDPOINT, for example http://127.0.0.1:8000 from
`docker run --rm -p 127.0.0.1:8000:8000 amazon/dynamodb-local -jar DynamoDBLocal.jar -inMemory`.
"""

from __future__ import annotations

import os
import uuid

import pytest

from agentic_harness.governance.finops.integrations.gateway.dynamodb import (
    DynamoDBGatewayCorrelationStore,
)
from agentic_harness.governance.finops.integrations.gateway.memory import (
    InMemoryGatewayCorrelationStore,
)

NOW = 1_800_000_000
ENDPOINT = os.environ.get("AIGP_DYNAMODB_LOCAL_ENDPOINT")


def scenario(store) -> list[object]:
    """Every conditional write the interceptor relies on, with its observable decision."""
    seen: list[object] = []
    seen.append(store.put_if_absent("r1", {"cost": 1}, ttl_seconds=600))
    seen.append(store.put_if_absent("r1", {"cost": 2}, ttl_seconds=600))
    first = store.claim_settlement("r1", lease_seconds=30)
    seen.append((first.acquired, first.reason))
    second = store.claim_settlement("r1", lease_seconds=30)
    seen.append((second.acquired, second.reason))
    seen.append(store.release_claim("r1", lease_token="not-the-owner"))
    seen.append(store.release_claim("r1", lease_token=first.lease_token))
    third = store.claim_settlement("r1", lease_seconds=30)
    seen.append((third.acquired, third.reason))
    with pytest.raises(Exception):
        store.mark_settled("r1", outcome="settled", lease_token="not-the-owner")
    settled = store.mark_settled("r1", outcome="settled", lease_token=third.lease_token)
    seen.append(settled.status)
    after = store.claim_settlement("r1", lease_seconds=30)
    seen.append((after.acquired, after.reason))
    missing = store.claim_settlement("absent", lease_seconds=30)
    seen.append((missing.acquired, missing.reason))
    return seen


EXPECTED = [
    True,
    False,
    (True, "acquired"),
    (False, "lease-held"),
    False,
    True,
    (True, "acquired"),
    "settled",
    (False, "already-settled"),
    (False, "missing"),
]


def test_fake_makes_the_contract_decisions():
    assert scenario(InMemoryGatewayCorrelationStore(clock=lambda: NOW)) == EXPECTED


@pytest.mark.allow_network
@pytest.mark.skipif(ENDPOINT is None, reason="isolated rung: set AIGP_DYNAMODB_LOCAL_ENDPOINT")
def test_dynamodb_local_makes_the_same_decisions_as_the_fake():
    import boto3
    from botocore.config import Config

    resource = boto3.resource(
        "dynamodb",
        endpoint_url=ENDPOINT,
        region_name="us-west-2",
        aws_access_key_id="local",
        aws_secret_access_key="local",
        config=Config(connect_timeout=2, read_timeout=5, retries={"total_max_attempts": 1}),
    )
    name = f"aigp-contract-{uuid.uuid4().hex[:8]}"
    table = resource.create_table(
        TableName=name,
        BillingMode="PAY_PER_REQUEST",
        AttributeDefinitions=[
            {"AttributeName": "request_id", "AttributeType": "S"},
            {"AttributeName": "status", "AttributeType": "S"},
            {"AttributeName": "expires_at_epoch", "AttributeType": "N"},
        ],
        KeySchema=[{"AttributeName": "request_id", "KeyType": "HASH"}],
        GlobalSecondaryIndexes=[{
            "IndexName": "pending-expiry",
            "KeySchema": [
                {"AttributeName": "status", "KeyType": "HASH"},
                {"AttributeName": "expires_at_epoch", "KeyType": "RANGE"},
            ],
            "Projection": {"ProjectionType": "ALL"},
        }],
    )
    try:
        table.wait_until_exists()
        store = DynamoDBGatewayCorrelationStore(name, resource=resource, clock=lambda: NOW)
        assert scenario(store) == EXPECTED
    finally:
        table.delete()
