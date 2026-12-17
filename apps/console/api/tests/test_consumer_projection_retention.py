"""Storage history never extends the current-proof freshness of measured facts."""
from copy import deepcopy
from datetime import timedelta
from decimal import Decimal
from types import SimpleNamespace

import pytest
from boto3.dynamodb.types import TypeSerializer

from apps.console.api.tests.test_approved_consumer_projection import (
    ARN,
    NOW,
    NativeQuery,
    binding,
    event,
)
from apps.console.api.tests.test_gateway_projection_authority import (
    configuration as approved_configuration,
)
from aigp_console_api.onboarding.canonical import content_digest
from aigp_console_api.onboarding.platform import registration_configuration_digest
from aigp_console_api.providers.aws.consumer_finops import ConsumerFinOpsProvider
from aigp_console_api.providers.aws.consumer_observations import ConsumerObservationsProvider
from aigp_console_api.providers.aws.consumer_projection import (
    DEFAULT_OBSERVATION_RETENTION_SECONDS,
    ConsumerObservation,
    ConsumerProjectionReader,
)
from aigp_console_api.providers.aws.consumer_telemetry import ConsumerTelemetryProvider
from aigp_console_api.providers.aws.platform_onboarding import AwsPlatformConfiguration
from aigp_console_api.providers.aws.shared_gateway import DynamoDBObservationWriter

DAY = 86400


def historical(event_type, *, age_days=2, number=1, ttl=None):
    row = event(event_type=event_type, number=number)
    observed = NOW - timedelta(days=age_days)
    row.update(observed_at=observed.isoformat(), expires_at=(observed + timedelta(seconds=120)).isoformat())
    for key in ("window_start", "window_end", "started_at", "ended_at"):
        if key in row["payload"]:
            row["payload"][key] = (observed - timedelta(seconds=2 if key.endswith("start") or key == "started_at" else 1)).isoformat()
    if ttl is not None:
        row["ttl"] = int(observed.timestamp()) + ttl
    return row


def native(row):
    value = {"pk": binding().partition_value, "sk": row["event_ref"], **row}
    return {key: TypeSerializer().serialize(item) for key, item in value.items()}


def reader(rows, *, retention=DEFAULT_OBSERVATION_RETENTION_SECONDS):
    return ConsumerProjectionReader(
        (binding(),), clients={ARN: NativeQuery([{"Items": [native(row) for row in rows]}])},
        now=lambda: NOW, retention_seconds=retention,
    )


def test_two_day_cost_and_request_history_survives_short_proof_expiry_without_becoming_fresh():
    cost = historical("cost", ttl=30 * DAY)
    measured = historical("metric", number=2, ttl=30 * DAY)
    costs = ConsumerFinOpsProvider(reader([cost])).query(application_ref="application:first", environment="environment:test")
    metrics = ConsumerObservationsProvider(reader([measured])).query(
        application_ref="application:first", environment="environment:test")
    assert costs.items[0].amount == Decimal("0.0123") and costs.items[0].status == "stale"
    assert metrics.metrics[0].value == Decimal(4) and metrics.metrics[0].status == "stale"
    assert costs.items[0].observed_at == metrics.metrics[0].observed_at == NOW - timedelta(days=2)
    assert costs.items[0].expires_at == metrics.metrics[0].expires_at == NOW - timedelta(days=2) + timedelta(seconds=120)
    assert costs.items[0].kind == "priced-usage" and costs.items[0].billing_class == "application-usage"
    assert metrics.metrics[0].evidence_class == "provider-live"
    assert not costs.truncated and not metrics.truncated


@pytest.mark.parametrize("with_ttl", [False, True])
def test_delayed_native_deletion_and_external_rows_cannot_escape_approved_retention(with_ttl):
    row = historical("cost", age_days=31, ttl=30 * DAY if with_ttl else None)
    rows, partial = reader([row]).query(application_ref="application:first", environment="environment:test")
    assert not rows and not partial


def test_exact_retention_boundary_is_excluded_without_extending_original_expiry():
    row = historical("metric", age_days=30, ttl=30 * DAY)
    assert reader([row]).query(application_ref="application:first", environment="environment:test") == ((), False)


def test_storage_expiry_cannot_hide_a_cross_scope_or_private_row_from_validation():
    row = historical("cost", age_days=31, ttl=30 * DAY)
    row["scope_ref"] = "application-environment:other"
    with pytest.raises(ValueError, match="approved"):
        reader([row]).query(application_ref="application:first", environment="environment:test")
    row = historical("cost", age_days=31, ttl=30 * DAY)
    row["payload"]["request_body"] = "private"
    with pytest.raises(ValueError):
        reader([row]).query(application_ref="application:first", environment="environment:test")


def test_external_no_ttl_history_is_bounded_and_remains_stale():
    row = historical("metric")
    result = ConsumerObservationsProvider(reader([row])).query(
        application_ref="application:first", environment="environment:test")
    assert len(result.metrics) == 1 and result.metrics[0].status == "stale"


def test_stale_health_and_budget_snapshots_are_not_current_despite_retained_storage():
    health = historical("health", ttl=30 * DAY)
    budget = historical("health", number=2, ttl=30 * DAY)
    budget.update(event_type="budget", payload={
        "budget_ref": "budget:first", "scope": "application", "period": "day",
        "currency": "USD", "limit": "10", "reserved": "0", "usage": "1",
        "supported_actions": ["reject"], "configured_action": "reject",
    })
    operational = ConsumerObservationsProvider(reader([health])).query(
        application_ref="application:first", environment="environment:test")
    costs = ConsumerFinOpsProvider(reader([budget])).query(
        application_ref="application:first", environment="environment:test")
    assert operational.health[0].health == "healthy" and operational.health[0].status == "stale"
    assert costs.budgets[0].status == "stale"
    telemetry = ConsumerTelemetryProvider(reader([health])).query(
        resource_ref="resource:first", application_ref="application:first", environment="environment:test")
    assert not telemetry.logs and telemetry.log_status == "unavailable"


def test_retained_trace_is_historical_evidence_and_cannot_create_current_health():
    row = historical("trace", ttl=30 * DAY)
    telemetry = ConsumerTelemetryProvider(reader([row])).query(
        resource_ref="resource:first", application_ref="application:first", environment="environment:test")
    assert len(telemetry.spans) == 1
    assert telemetry.spans[0].ended_at < NOW - timedelta(days=1)
    assert "history" in telemetry.reason and "do not prove current health" in telemetry.reason
    assert not telemetry.logs and telemetry.log_status == "unavailable"


@pytest.mark.parametrize("ttl", [120, 30 * DAY])
def test_current_legacy_and_retained_rows_keep_same_fresh_fact(ttl):
    row = event()
    row["ttl"] = int(NOW.timestamp()) + ttl
    result = ConsumerFinOpsProvider(reader([row])).query(application_ref="application:first", environment="environment:test")
    assert result.items[0].status == "fresh"
    assert result.items[0].expires_at == NOW + timedelta(seconds=120)


@pytest.mark.parametrize("ttl", [301, 29 * DAY, 31 * DAY, Decimal("2592000.1")])
def test_arbitrary_storage_ttl_cannot_broaden_or_shorten_approved_history(ttl):
    row = event()
    row["ttl"] = int(NOW.timestamp()) + ttl
    with pytest.raises(ValueError, match="TTL"):
        reader([row]).query(application_ref="application:first", environment="environment:test")


@pytest.mark.parametrize("value", [True, 0, DAY - 1, 91 * DAY, 30.0, "2592000"])
def test_retention_is_strictly_deployment_bound_for_reader_and_writer(value):
    with pytest.raises(ValueError, match="retention"):
        reader([], retention=value)
    with pytest.raises(ValueError, match="retention"):
        DynamoDBObservationWriter(SimpleNamespace(), binding(), retention_seconds=value)


def test_writer_deterministically_retains_facts_without_rewriting_proof_timestamps_or_money():
    row = ConsumerObservation.model_validate(event())
    writes = []
    writer = DynamoDBObservationWriter(SimpleNamespace(put_item=lambda **kwargs: writes.append(kwargs)),
                                      binding(), retention_seconds=7 * DAY)
    writer.put(row)
    item = writes[0]["Item"]
    assert item["ttl"] == int(NOW.timestamp()) + 7 * DAY
    assert ConsumerObservation.model_validate({key: value for key, value in item.items() if key not in {"pk", "sk", "ttl"}}) == row
    assert item["payload"]["amount"] == "0.0123"
    assert item["payload"]["ledger_event_ref"] == row.event_ref


class ExistingTable:
    def __init__(self, item):
        self.item = item

    def put_item(self, **_kwargs):
        error = RuntimeError("already written")
        error.response = {"Error": {"Code": "ConditionalCheckFailedException"}}
        raise error

    def get_item(self, **kwargs):
        assert kwargs["ConsistentRead"]
        return {"Item": deepcopy(self.item)}


def test_idempotent_legacy_retry_does_not_rewrite_old_storage_or_immutable_usage():
    row = ConsumerObservation.model_validate(event())
    writes = []
    DynamoDBObservationWriter(SimpleNamespace(put_item=lambda **kwargs: writes.append(kwargs)), binding()).put(row)
    stored = writes[0]["Item"]
    stored["ttl"] = int(row.expires_at.timestamp())
    table = ExistingTable(stored)
    DynamoDBObservationWriter(table, binding()).put(row)
    assert table.item["ttl"] == int(row.expires_at.timestamp())
    conflicting = deepcopy(stored)
    conflicting["payload"]["amount"] = "1.00"
    with pytest.raises(ValueError, match="conflicts"):
        DynamoDBObservationWriter(ExistingTable(conflicting), binding()).put(row)


def test_platform_retention_changes_full_authority_but_not_shared_money_or_feed_binding():
    value = approved_configuration()
    old = AwsPlatformConfiguration.model_validate(value)
    updated = AwsPlatformConfiguration.model_validate({
        **value, "consumer_observation_retention_seconds": 7 * DAY,
    })
    assert old.consumer_observation_retention_seconds == 30 * DAY
    assert content_digest(old.shared_gateway) == content_digest(updated.shared_gateway)
    assert old.consumer_projection_bindings == updated.consumer_projection_bindings
    assert content_digest(old) != content_digest(updated)
    assert registration_configuration_digest(old) != registration_configuration_digest(updated)
    with pytest.raises(ValueError):
        AwsPlatformConfiguration.model_validate({**value, "consumer_observation_retention_seconds": 91 * DAY})


def test_feed_only_retention_still_binds_registration_while_unused_defaults_keep_legacy_authority():
    value = approved_configuration()
    value.pop("shared_gateway")
    default = AwsPlatformConfiguration.model_validate(value)
    changed = AwsPlatformConfiguration.model_validate({**value, "consumer_observation_retention_seconds": 7 * DAY})
    assert registration_configuration_digest(default) != registration_configuration_digest(changed)
    value["consumer_projection_bindings"] = []
    default = AwsPlatformConfiguration.model_validate(value)
    changed = AwsPlatformConfiguration.model_validate({**value, "consumer_observation_retention_seconds": 7 * DAY})
    assert registration_configuration_digest(default) == registration_configuration_digest(changed)
    assert content_digest(default) != content_digest(changed)


@pytest.mark.parametrize("provider_module", [
    "consumer_finops", "consumer_observations", "consumer_telemetry",
])
def test_production_reader_factories_share_reviewed_deployment_retention(monkeypatch, provider_module):
    from importlib import import_module

    configuration = SimpleNamespace(
        consumer_projection_bindings=(binding(),), consumer_observation_retention_seconds=7 * DAY,
    )
    monkeypatch.setattr(
        "aigp_console_api.providers.aws.platform_onboarding.load_configuration",
        lambda: configuration,
    )
    provider = import_module("aigp_console_api.providers.aws." + provider_module).factory()
    assert provider.reader.retention_seconds == 7 * DAY
    assert provider.reader.bindings == configuration.consumer_projection_bindings
