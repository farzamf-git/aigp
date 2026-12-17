"""Exact authoritative feed probes with controlled native clients, no live claim."""
from copy import deepcopy
from datetime import UTC, datetime, timedelta
from decimal import Decimal
from types import SimpleNamespace

import pytest
from boto3.dynamodb.types import TypeSerializer

from aigp_console_api.providers.aws.consumer_finops import ConsumerFinOpsProvider
from aigp_console_api.providers.aws.consumer_projection import (
    ConsumerObservation,
    ConsumerProjectionBinding,
    ConsumerProjectionReader,
)
from aigp_console_api.providers.aws.consumer_telemetry import ConsumerTelemetryProvider

NOW = datetime(2026, 10, 23, 10, 30, tzinfo=UTC)
ARN = "arn:aws:dynamodb:us-west-2:123456789012:table/approved-feed"


def binding(name="first", **values):
    return ConsumerProjectionBinding(
        binding_ref=f"binding:{name}", application_ref=f"application:{name}",
        environment="environment:test", scope_ref=f"application-environment:{name}-test",
        table_arn=ARN, partition_value=f"OBS#{name}#test", resource_refs=(f"resource:{name}",),
        permitted_sources=("ledger:approved",), permitted_operations=("tool.invoke",), **values)


def event(name="first", event_type="cost", number=1):
    payload = {"kind": "priced-usage", "amount": "0.0123", "currency": "USD",
               "window_start": (NOW - timedelta(minutes=5)).isoformat(),
               "window_end": (NOW - timedelta(seconds=1)).isoformat(),
               "ledger_ref": f"ledger:{name}", "ledger_event_ref": f"event:{number}"}
    if event_type == "trace":
        payload = {"trace_ref": f"trace:{number}", "span_ref": f"span:{number}",
                   "operation": "tool.invoke", "started_at": (NOW - timedelta(seconds=2)).isoformat(),
                   "ended_at": (NOW - timedelta(seconds=1)).isoformat(), "status": "ok"}
    elif event_type == "health":
        payload = {"status": "healthy", "reason_code": "ordinary-request-verified"}
    elif event_type == "metric":
        payload = {"metric": "requests", "value": "4", "unit": "Count", "statistic": "Sum",
                   "window_start": (NOW - timedelta(minutes=5)).isoformat(),
                   "window_end": (NOW - timedelta(seconds=1)).isoformat()}
    return dict(schema_version="aigp.consumer-observation.v1", event_ref=f"event:{number}",
                event_type=event_type, application_ref=f"application:{name}", environment="environment:test",
                scope_ref=f"application-environment:{name}-test", resource_ref=f"resource:{name}",
                owner_ref="owner:platform", source="ledger:approved", evidence_class="provider-live",
                billing_class="application-usage", observed_at=NOW.isoformat(),
                expires_at=(NOW + timedelta(seconds=120)).isoformat(), release_ref="release:approved", payload=payload)


def native(row, partition="OBS#first#test"):
    value = {"pk": partition, "sk": row["event_ref"], **row}
    return {key: TypeSerializer().serialize(value) for key, value in value.items()}


class NativeQuery:
    meta = SimpleNamespace(region_name="us-west-2")

    def __init__(self, pages):
        self.pages, self.requests = pages, []

    def query(self, **values):
        self.requests.append(values)
        return deepcopy(self.pages[len(self.requests) - 1])

    def scan(self, **_):
        raise AssertionError("Authoritative scope feeds must never scan")


def reader(client, bindings=None):
    return ConsumerProjectionReader(bindings or (binding(),), clients={ARN: client}, now=lambda: NOW)


def test_query_exact_partition_and_two_isolated_scope_aliases():
    client = NativeQuery([{"Items": [native(event())]},
                          {"Items": [native(event("second"), "OBS#second#test")]}])
    provider = ConsumerFinOpsProvider(reader(client, (binding(), binding("second"))))
    first = provider.query(application_ref="application-environment:first-test", environment="environment:test")
    second = provider.query(application_ref="application:second", environment="environment:test")
    assert first.items[0].amount == Decimal("0.0123")
    assert first.items[0].billing_class == "application-usage" and first.items[0].evidence_class == "provider-live"
    assert first.items[0].application_ref == "application-environment:first-test"
    assert second.items[0].resource_ref == "resource:second"
    assert [query["ExpressionAttributeValues"] for query in client.requests] == [
        {":partition": {"S": "OBS#first#test"}}, {":partition": {"S": "OBS#second#test"}}]
    assert all(query["KeyConditionExpression"] == "#pk = :partition" and query["ConsistentRead"]
               and query["TableName"] == "approved-feed" for query in client.requests)


@pytest.mark.parametrize("overrides", [{"application_ref": "application:foreign"},
    {"environment": "environment:foreign"}, {"resource_ref": "resource:foreign"}])
def test_cross_scope_query_is_denied_before_native_io(overrides):
    client = NativeQuery([])
    values = dict(application_ref="application:first", environment="environment:test", resource_ref="resource:first")
    values.update(overrides)
    with pytest.raises(ValueError, match="exact approved"):
        reader(client).query(**values)
    assert not client.requests


@pytest.mark.parametrize("field,value", [("application_ref", "application:other"),
    ("scope_ref", "application-environment:other-test"), ("resource_ref", "resource:foreign"),
    ("source", "ledger:unapproved"), ("observed_at", (NOW + timedelta(seconds=1)).isoformat()),
    ("expires_at", (NOW + timedelta(hours=1)).isoformat())])
def test_foreign_or_unapproved_rows_fail_whole_page_without_partial_leak(field, value):
    bad = event(number=2)
    bad[field] = value
    client = NativeQuery([{"Items": [native(event()), native(bad)]}])
    with pytest.raises(ValueError):
        reader(client).query(application_ref="application:first", environment="environment:test")


@pytest.mark.parametrize("mutate", [
    lambda row: row["payload"].update(amount="NaN"),
    lambda row: row["payload"].update(amount="Infinity"),
    lambda row: row["payload"].update(ledger_event_ref="event:other"),
    lambda row: row["payload"].update(request_body="private customer document"),
    lambda row: row.update(access_token="private"),
    lambda row: row.update(billing_class="ordinary-caller-claims-cost-free"),
])
def test_closed_payload_rejects_nonfinite_amounts_body_tokens_and_accounting_tamper(mutate):
    row = event()
    mutate(row)
    with pytest.raises(ValueError):
        ConsumerObservation.model_validate(row)


def test_content_free_telemetry_preserves_lineage_without_consumer_log_messages():
    client = NativeQuery([{"Items": [native(event(event_type="trace")), native(event(event_type="health", number=2))]}])
    response = ConsumerTelemetryProvider(reader(client)).query(
        resource_ref="resource:first", application_ref="application:first", environment="environment:test")
    assert response.spans[0].operation == "tool.invoke" and "release:approved" in response.spans[0].evidence_refs
    assert response.logs[0].message == "Observed application health: healthy."
    assert response.trace_status == "available" and response.log_status == "available"
    assert "request_body" not in response.model_dump_json()


def test_duplicate_events_are_idempotent_and_conflicting_bytes_fail_closed():
    client = NativeQuery([{"Items": [native(event()), native(event())]}])
    rows, truncated = reader(client).query(application_ref="application:first", environment="environment:test")
    assert len(rows) == 1 and not truncated
    bad = event()
    bad["payload"]["amount"] = "1"
    client = NativeQuery([{"Items": [native(event()), native(bad)]}])
    with pytest.raises(ValueError, match="conflicting content"):
        reader(client).query(application_ref="application:first", environment="environment:test")


def test_bounded_pagination_preserves_exact_partition_and_marks_partial():
    marker = {"pk": {"S": "OBS#first#test"}, "sk": {"S": "event:1"}}
    client = NativeQuery([{"Items": [native(event())], "LastEvaluatedKey": marker},
                          {"Items": [native(event(number=2))], "LastEvaluatedKey": {
                              **marker, "sk": {"S": "event:2"}}}])
    rows, partial = reader(client, (binding(maximum_pages=2),)).query(
        application_ref="application:first", environment="environment:test")
    assert len(rows) == 2 and partial and len(client.requests) == 2
    assert client.requests[1]["ExclusiveStartKey"] == marker


@pytest.mark.parametrize("marker", [
    {"pk": {"S": "OBS#other#test"}, "sk": {"S": "event:1"}},
    {"pk": {"S": "OBS#first#test"}, "sk": {"N": "1"}},
    {"pk": {"S": "OBS#first#test"}, "sk": {"S": "event:1"}, "extra": {"S": "private"}},
])
def test_pagination_cannot_escape_or_change_approved_key_shape(marker):
    client = NativeQuery([{"Items": [], "LastEvaluatedKey": marker}])
    with pytest.raises(ValueError, match="pagination"):
        reader(client).query(application_ref="application:first", environment="environment:test")


def test_repeated_native_continuation_fails_closed():
    marker = {"pk": {"S": "OBS#first#test"}, "sk": {"S": "event:1"}}
    client = NativeQuery([{"Items": [], "LastEvaluatedKey": marker}] * 2)
    with pytest.raises(ValueError, match="repeated"):
        reader(client).query(application_ref="application:first", environment="environment:test")
    assert len(client.requests) == 2


def test_measured_operational_provider_keeps_canary_and_application_classes_separate():
    from aigp_console_api.providers.aws.consumer_observations import ConsumerObservationsProvider
    measured = event(event_type="metric")
    measured["billing_class"] = "validation-canary"
    client = NativeQuery([{"Items": [native(measured), native(event(event_type="health", number=2))]}])
    result = ConsumerObservationsProvider(reader(client)).query(
        application_ref="application-environment:first-test", environment="environment:test")
    assert result.metrics[0].value == Decimal(4)
    assert result.metrics[0].canonical_application_ref == "application:first"
    assert result.metrics[0].billing_class == "validation-canary" and result.metrics[0].status == "fresh"
    assert result.health[0].billing_class == "application-usage" and result.health[0].health == "healthy"


def test_expired_measured_health_is_stale_even_when_last_record_was_healthy():
    from aigp_console_api.providers.aws.consumer_observations import ConsumerObservationsProvider
    stale = event(event_type="health")
    stale["observed_at"] = (NOW - timedelta(minutes=10)).isoformat()
    stale["expires_at"] = (NOW - timedelta(minutes=9)).isoformat()
    result = ConsumerObservationsProvider(reader(NativeQuery([{"Items": [native(stale)]}]))).query(
        application_ref="application:first", environment="environment:test")
    assert result.health[0].status == "stale"


def test_usage_feed_cannot_publish_metered_invoice_without_reviewed_cost_kind_authority():
    invoice = event()
    invoice["payload"]["kind"] = "billed"
    with pytest.raises(ValueError, match="approved"):
        ConsumerFinOpsProvider(reader(NativeQuery([{"Items": [native(invoice)]}]))).query(
            application_ref="application:first", environment="environment:test")


def test_authoritative_budget_balances_keep_only_current_snapshot_per_budget():
    budget = event(event_type="health")
    budget["event_type"] = "budget"
    budget["payload"] = dict(budget_ref="budget:approved", scope="application", period="day", currency="USD",
                             limit="10", reserved="0.15", usage="1.23", supported_actions=["reject"], configured_action="reject")
    previous = deepcopy(budget)
    previous["event_ref"] = "event:2"
    previous["observed_at"] = (NOW - timedelta(minutes=1)).isoformat()
    previous["payload"]["usage"] = "1"
    result = ConsumerFinOpsProvider(reader(NativeQuery([{"Items": [native(budget), native(previous)]}]))).query(
        application_ref="application:first", environment="environment:test")
    assert not result.items and len(result.budgets) == 1
    assert result.budgets[0].usage == Decimal("1.23") and result.budgets[0].configured_action == "reject"
