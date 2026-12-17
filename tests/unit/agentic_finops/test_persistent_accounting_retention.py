"""Conditional in-memory DynamoDB adapter; no provider clients are created."""

from __future__ import annotations

import copy
import json
from datetime import UTC, datetime, timedelta
from decimal import Decimal
from types import SimpleNamespace

import pytest

from agentic_harness.governance.finops import (
    AllocationContext,
    CostEstimate,
    DynamoDBBudgetLedger,
)
from agentic_harness.governance.finops.contracts.models import ReservationRequest
from agentic_harness.governance.finops.integrations.gateway import DynamoDBGatewayCorrelationStore
from agentic_harness.governance.finops.providers.aws import runtime_processor
from agentic_harness.governance.finops.retention import validate_persistent_storage_retention

NOW = datetime.now(UTC).replace(microsecond=0)


class ConditionalFailure(Exception):
    pass


class TransactionCancelled(Exception):
    response = {"CancellationReasons": [{"Code": "ConditionalCheckFailed"}]}


class Table:
    """Atomic conditional key writes plus an independent physical TTL sweep."""

    name = "accounting"

    def __init__(self):
        self.items = {}
        self.meta = SimpleNamespace(client=self)
        self.exceptions = SimpleNamespace(
            ConditionalCheckFailedException=ConditionalFailure,
            TransactionCanceledException=TransactionCancelled,
        )

    @staticmethod
    def key(value):
        if "request_id" in value:
            return ("request_id", value["request_id"])
        return (value["pk"], value["sk"])

    def get_item(self, *, Key, ConsistentRead=True):
        assert ConsistentRead is True
        row = self.items.get(self.key(Key))
        return {} if row is None else {"Item": copy.deepcopy(row)}

    def put_item(self, *, Item, ConditionExpression):
        assert ConditionExpression in (
            "attribute_not_exists(pk)", "attribute_not_exists(request_id)",
        )
        key = self.key(Item)
        if key in self.items:
            raise ConditionalFailure
        self.items[key] = copy.deepcopy(Item)

    def update_item(self, *, Key, UpdateExpression, ConditionExpression,
                    ExpressionAttributeValues, ExpressionAttributeNames=None, **_kwargs):
        key = self.key(Key)
        row = self.items.get(key)
        values = ExpressionAttributeValues
        names = ExpressionAttributeNames or {}
        if row is None:
            raise ConditionalFailure
        if "expires_at_epoch > :now" in ConditionExpression and row["expires_at_epoch"] <= values[":now"]:
            raise ConditionalFailure
        if "expires_at_epoch <= :now" in ConditionExpression and row["expires_at_epoch"] > values[":now"]:
            raise ConditionalFailure
        if "#status = :reserved OR" in ConditionExpression:
            available = row["status"] == values[":reserved"] or (
                row["status"] == values[":settling"] and row["lease_until"] < values[":now"]
            )
            if not available:
                raise ConditionalFailure
        else:
            for placeholder in (":current_status", ":settling"):
                if f"#status = {placeholder}" in ConditionExpression and row["status"] != values[placeholder]:
                    raise ConditionalFailure
        if "lease_token = :lease_token" in ConditionExpression and row.get("lease_token") != values[":lease_token"]:
            raise ConditionalFailure
        changed = copy.deepcopy(row)
        set_part = UpdateExpression.removeprefix("SET ").split(" REMOVE ", 1)[0].split(" ADD ", 1)[0]
        for assignment in set_part.split(", "):
            attribute, value = assignment.split(" = ", 1)
            changed[names.get(attribute, attribute)] = copy.deepcopy(values[value])
        if " ADD " in UpdateExpression:
            attribute, value = UpdateExpression.split(" ADD ", 1)[1].split()
            changed[attribute] = changed.get(attribute, Decimal("0")) + values[value]
        if " REMOVE " in UpdateExpression:
            for attribute in UpdateExpression.split(" REMOVE ", 1)[1].split(", "):
                changed.pop(names.get(attribute, attribute), None)
        self.items[key] = changed
        return {"Attributes": copy.deepcopy(changed)}

    def transact_write_items(self, *, TransactItems):
        before = copy.deepcopy(self.items)
        try:
            for action in TransactItems:
                operation, request = next(iter(action.items()))
                parameters = {key: value for key, value in request.items() if key != "TableName"}
                if operation == "Put":
                    self.put_item(**parameters)
                else:
                    assert operation == "Update"
                    self.update_item(**parameters)
        except ConditionalFailure:
            self.items = before
            raise TransactionCancelled from None

    def sweep_physical_ttl(self, epoch):
        self.items = {key: row for key, row in self.items.items()
                      if "ttl" not in row or row["ttl"] > epoch}


def ledger(table):
    resource = SimpleNamespace(Table=lambda _name: table, meta=table.meta)
    return DynamoDBBudgetLedger(table.name, resource=resource)


def request():
    return ReservationRequest(
        reservation_id="reservation:permanent", subject_ref="principal:original",
        amount=Decimal("0.16"), windows=(),
        allocation=AllocationContext(
            application="application:original", environment="production", use_case="retention-test",
        ),
        estimate=CostEstimate(amount=Decimal("0.16"), rate_card_version="price:original"),
        expires_at=NOW + timedelta(seconds=900), correlation_ref="request:original",
    )


@pytest.mark.parametrize("version", [True, 1.0, 0, 2, Decimal("NaN"), Decimal("1.5")])
def test_unknown_or_ambiguous_persistent_retention_versions_fail_closed(version):
    with pytest.raises(ValueError):
        validate_persistent_storage_retention({"storage_retention_version": version})


def test_native_decimal_version_is_valid_but_physical_ttl_is_not():
    validate_persistent_storage_retention({"storage_retention_version": Decimal("1")})
    with pytest.raises(ValueError):
        validate_persistent_storage_retention({"storage_retention_version": 1, "ttl": 9999999999})


@pytest.mark.parametrize("settled", [False, True])
def test_correlation_survives_old_ttl_horizon_without_extending_deadline_or_replay(settled):
    table = Table()
    clock = {"now": 100}
    resource = SimpleNamespace(Table=lambda _name: table)
    store = DynamoDBGatewayCorrelationStore(table.name, resource=resource, clock=lambda: clock["now"])
    document = {"reservations": [{"reservation_id": "reservation:original", "amount": "0.16"}]}
    assert store.put_if_absent("request:original", document, ttl_seconds=5)
    if settled:
        claim = store.claim_settlement("request:original")
        store.mark_settled("request:original", outcome="unknown", lease_token=claim.lease_token)
    original = copy.deepcopy(table.items)
    clock["now"] += 365 * 86400
    table.sweep_physical_ttl(clock["now"])
    retained = store.get("request:original")
    assert retained.document == document and retained.expires_at == 105
    assert retained.status == ("settled" if settled else "reserved")
    assert not store.claim_settlement("request:original").acquired
    assert not store.put_if_absent("request:original", {"reservations": []}, ttl_seconds=5)
    assert table.items == original
    validate_persistent_storage_retention(next(iter(table.items.values())))


@pytest.mark.parametrize("committed", [False, True])
def test_reservation_survives_original_deadline_without_money_or_identity_changes(committed):
    table = Table()
    owner = ledger(table)
    original_request = request()
    reservation = owner.reserve(original_request)
    if committed:
        reservation = owner.commit(reservation, Decimal("0.16"))
    original = copy.deepcopy(table.items)
    stored = next(iter(original.values()))
    assert stored["expires_at_epoch"] == int(original_request.expires_at.timestamp())
    validate_persistent_storage_retention(stored)
    table.sweep_physical_ttl(int((NOW + timedelta(days=365)).timestamp()))
    assert table.items == original
    assert owner.reserve(original_request).reservation_id == reservation.reservation_id
    assert table.items == original
    changed = original_request.model_copy(update={"amount": Decimal("0.01")})
    with pytest.raises(ValueError, match="different request data"):
        owner.reserve(changed)
    assert table.items == original


def test_runtime_session_and_usage_marker_remain_after_horizon_and_do_not_reapply_usage():
    table = Table()
    owner = ledger(table)
    reservation = owner.reserve(request())
    owner.bind_runtime_session(
        reservation, resource_arn="runtime:original", session_id="session:original",
        timeout=timedelta(seconds=900),
    )
    owner.reconcile_runtime_session(
        resource_arn="runtime:original", session_id="session:original",
        actual_amount=Decimal("0.05"), observed_at=NOW, observation_ref="usage:original",
    )
    original = copy.deepcopy(table.items)
    for row in original.values():
        validate_persistent_storage_retention(row)
    table.sweep_physical_ttl(int((NOW + timedelta(days=365)).timestamp()))
    assert owner.reconcile_runtime_session(
        resource_arn="runtime:original", session_id="session:original",
        actual_amount=Decimal("0.05"), observed_at=NOW + timedelta(days=365),
        observation_ref="usage:original",
    ) is None
    assert table.items == original


def test_standalone_runtime_usage_marker_and_outbox_keep_permanent_replay_exclusion():
    table = Table()
    correlation = {
        "pk": "runtime", "sk": "session", "status": "active",
        "active_reservation_ids": {"reservation:original"}, "observed_amount": Decimal("0"),
    }
    table.items[table.key(correlation)] = copy.deepcopy(correlation)
    record = {"event_timestamp": NOW.isoformat(), "agent.runtime.vcpu.hours.used": "0.5"}
    event = {"event_id": "usage:original", "amount": "0.16"}
    assert runtime_processor._accumulate_usage(table, correlation, record, Decimal("0.16"), event)
    original = copy.deepcopy(table.items)
    retained = [row for row in original.values() if row.get("entity_type") in {
        "runtime-usage-record", "usage-outbox",
    }]
    assert len(retained) == 2
    for row in retained:
        validate_persistent_storage_retention(row)
    table.sweep_physical_ttl(int((NOW + timedelta(days=365)).timestamp()))
    assert runtime_processor._accumulate_usage(table, correlation, record, Decimal("0.16"), event) is False
    assert table.items == original


def test_legacy_correlation_is_read_without_mutating_existing_ttl():
    table = Table()
    row = {"request_id": "legacy", "document_json": json.dumps({"original": True}),
           "expires_at_epoch": 105, "status": "settled", "ttl": 105 + 86400}
    table.items[table.key(row)] = copy.deepcopy(row)
    resource = SimpleNamespace(Table=lambda _name: table)
    store = DynamoDBGatewayCorrelationStore(table.name, resource=resource, clock=lambda: 100)
    assert store.get("legacy").document == {"original": True}
    assert table.items[table.key(row)] == row


def test_a_reservation_item_carries_the_session_and_trace_join_keys_only_when_sent():
    table = Table()
    ledger(table).reserve(request().model_copy(update={"session_id": "conv-1", "trace_id": "4bf92f35"}))
    (stored,) = table.items.values()
    assert (stored["session_id"], stored["trace_id"]) == ("conv-1", "4bf92f35")
    other = Table()
    ledger(other).reserve(request())
    assert not {"session_id", "trace_id"} & set(next(iter(other.items.values())))


def test_dynamodb_mark_settled_repeat_after_lost_response_is_idempotent():
    table = Table()
    resource = SimpleNamespace(Table=lambda _name: table)
    store = DynamoDBGatewayCorrelationStore(table.name, resource=resource, clock=lambda: 100)
    assert store.put_if_absent("request:once", {"reservations": []}, ttl_seconds=5)
    claim = store.claim_settlement("request:once")
    first = store.mark_settled("request:once", outcome="success", lease_token=claim.lease_token,
                               settlement_ref="usage:1")
    # The write landed but its response was lost: the same call again returns the same record.
    assert store.mark_settled("request:once", outcome="success", lease_token=claim.lease_token,
                              settlement_ref="usage:1") == first
    with pytest.raises(ConditionalFailure):
        store.mark_settled("request:once", outcome="unknown", lease_token=claim.lease_token)
