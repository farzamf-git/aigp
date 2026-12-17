"""Actual scoped HTTP journeys over a closed controlled consumer feed."""
from copy import deepcopy
from dataclasses import replace
from datetime import timedelta
from types import SimpleNamespace

import pytest

from apps.console.api.tests.test_approved_consumer_projection import ARN, NativeQuery, event, native
from apps.console.api.tests.test_enterprise_insights_http import native_http as base_native_http
from apps.console.api.tests.test_enterprise_insights_http import query, use_principal
from apps.console.api.tests.test_onboarding_lifecycle import principal
from aigp_console_api.contracts import utc_now
from aigp_console_api.onboarding.platform import ENTRY_KIND, RegisteredService
from aigp_console_api.operations_contracts import ResourceTelemetry, TraceSpan
from aigp_console_api.providers.aws.consumer_projection import (
    ConsumerProjectionBinding,
    ConsumerProjectionReader,
)
from aigp_console_api.providers.aws.consumer_telemetry import ConsumerTelemetryProvider


@pytest.fixture
def native_http(monkeypatch):
    return base_native_http.__wrapped__(monkeypatch)


def configure(service, binding, *, resource="provider:approved", changes=None):
    entry = service.repository.get(binding.scope_ref, ENTRY_KIND, "entry:gateway", RegisteredService)
    updated = entry.model_copy(update={"revision": entry.revision + 1,
        "service": entry.service.model_copy(update={"provider_binding_ref": resource})})
    service.repository.replace(binding.scope_ref, ENTRY_KIND, entry.ref, updated, entry.revision)
    now = utc_now()
    rows = []
    for kind, number in (("trace", 1), ("health", 2)):
        row = event(event_type=kind, number=number)
        row.update(application_ref=binding.application_ref, environment=binding.environment,
            scope_ref=binding.scope_ref, resource_ref=resource, observed_at=now.isoformat(),
            expires_at=(now + timedelta(seconds=120)).isoformat())
        if kind == "trace":
            row["payload"].update(started_at=(now - timedelta(seconds=2)).isoformat(),
                ended_at=(now - timedelta(seconds=1)).isoformat())
        if changes:
            changes(row)
        rows.append(row)
    feed = ConsumerProjectionBinding(binding_ref="feed:exact", application_ref=binding.application_ref,
        scope_ref=binding.scope_ref, environment=binding.environment, table_arn=ARN,
        partition_value="OBS#exact", resource_refs=(resource,), permitted_sources=("ledger:approved",),
        permitted_operations=("tool.invoke",))
    client = NativeQuery([{"Items": [native(row, "OBS#exact") for row in rows]}])
    service.consumer_telemetry_provider = ConsumerTelemetryProvider(ConsumerProjectionReader(
        (feed,), clients={ARN: client}, now=lambda: now))
    return client, entry, rows


ACTIONS = "fleet:read,registry:read,observability:read,evidence:query,health:read"


def test_exact_registry_binding_exposes_persisted_trace_and_health_summary_without_readiness_claim(native_http):
    client, _, service, binding, _ = native_http
    feed, _, _ = configure(service, binding)
    use_principal(client, principal(actions=ACTIONS, scopes=binding.scope_ref))
    response = client.get("/v1/operations/resources/entry:gateway", params=query(binding))
    assert response.status_code == 200, response.text
    result = response.json()
    assert result["telemetry_resource_ref"] == "provider:approved"
    assert result["trace_status"] == result["log_status"] == "available"
    assert result["instance"]["status"] == "registered" and result["instance"]["inventory"] is None
    assert result["instance"]["configuration"] == {}
    assert result["spans"][0]["resource_ref"] == "entry:gateway"
    assert result["spans"][0]["application_ref"] == binding.scope_ref
    assert "provider:approved" in result["spans"][0]["evidence_refs"]
    assert result["logs"][0]["message"] == "Observed application health: healthy."
    assert "not raw CloudWatch logs" in result["telemetry_reason"]
    assert feed.requests[0]["ExpressionAttributeValues"] == {":partition": {"S": "OBS#exact"}}
    assert feed.requests[0]["ConsistentRead"] is True and feed.requests[0]["Limit"] == 100
    assert result["events"] == result["evidence"] == []


GATEWAY = "arn:aws:bedrock-agentcore:us-west-2:123456789012:gateway/controlled-gateway"


def bind_physical_location(service, binding, *, location=GATEWAY,
                           provider="binding:aigp-production-gateway"):
    entry = service.repository.get(binding.scope_ref, ENTRY_KIND, "entry:gateway", RegisteredService)
    changed = entry.model_copy(update={"revision": entry.revision + 1,
        "service": entry.service.model_copy(update={
            "location_ref": location, "provider_binding_ref": provider})})
    service.repository.replace(binding.scope_ref, ENTRY_KIND, entry.ref, changed, entry.revision)


def test_logical_binding_and_exact_physical_gateway_location_select_actual_allowed_span(native_http):
    client, _, service, binding, _ = native_http
    feed, _, _ = configure(service, binding, resource=GATEWAY)
    bind_physical_location(service, binding)
    use_principal(client, principal(actions=ACTIONS, scopes=binding.scope_ref))
    value = client.get("/v1/operations/resources/entry:gateway", params=query(binding)).json()
    assert value["trace_status"] == "available" and len(value["spans"]) == 1
    assert value["telemetry_resource_ref"] == GATEWAY
    assert GATEWAY in value["spans"][0]["evidence_refs"]
    assert value["spans"][0]["resource_ref"] == "entry:gateway"
    assert value["instance"]["inventory"] is None
    assert len(feed.requests) == 1


def test_physical_location_is_preferred_when_logical_binding_is_also_explicitly_allowed(native_http):
    client, _, service, binding, _ = native_http
    feed, _, _ = configure(service, binding, resource=GATEWAY)
    bind_physical_location(service, binding)
    reader = service.consumer_telemetry_provider.reader
    reader.bindings = (reader.bindings[0].model_copy(update={
        "resource_refs": (GATEWAY, "binding:aigp-production-gateway")}),)
    use_principal(client, principal(actions=ACTIONS, scopes=binding.scope_ref))
    value = client.get("/v1/operations/resources/entry:gateway", params=query(binding)).json()
    assert value["telemetry_resource_ref"] == GATEWAY and value["spans"]
    assert len(feed.requests) == 1


@pytest.mark.parametrize("changes", [
    {"application_ref": "application:foreign", "scope_ref": "scope:foreign"},
    {"environment": "environment:foreign"},
    {"resource_refs": ("arn:aws:bedrock-agentcore:us-west-2:123456789012:gateway/retired-gateway",)},
])
def test_wrong_workspace_or_retired_resource_allowlist_denies_before_feed_query(native_http, changes):
    client, _, service, binding, _ = native_http
    feed, _, _ = configure(service, binding, resource=GATEWAY)
    bind_physical_location(service, binding)
    reader = service.consumer_telemetry_provider.reader
    reader.bindings = (reader.bindings[0].model_copy(update=changes),)
    use_principal(client, principal(actions=ACTIONS, scopes=binding.scope_ref))
    value = client.get("/v1/operations/resources/entry:gateway", params=query(binding)).json()
    assert not value["spans"] and not value["logs"]
    assert value["telemetry_resource_ref"] is None and feed.requests == []


def test_catalogue_ref_fallback_requires_its_own_exact_feed_allowlist(native_http):
    client, _, service, binding, _ = native_http
    feed, _, _ = configure(service, binding, resource="entry:gateway")
    bind_physical_location(service, binding)
    use_principal(client, principal(actions=ACTIONS, scopes=binding.scope_ref))
    value = client.get("/v1/operations/resources/entry:gateway", params=query(binding)).json()
    assert value["telemetry_resource_ref"] == "entry:gateway" and value["spans"]
    assert len(feed.requests) == 1


def test_selector_cannot_return_an_unpersisted_reference_or_query_it(native_http):
    client, _, service, binding, _ = native_http
    configure(service, binding)
    reads = []
    service.consumer_telemetry_provider = SimpleNamespace(
        select_resource=lambda **_: "provider:unpersisted",
        query=lambda **kwargs: reads.append(kwargs))
    use_principal(client, principal(actions=ACTIONS, scopes=binding.scope_ref))
    value = client.get("/v1/operations/resources/entry:gateway", params=query(binding)).json()
    assert not value["spans"] and not value["logs"] and reads == []


def test_dashboard_selection_lists_only_actual_registered_metadata_and_exact_workspace(native_http):
    client, _, service, binding, other = native_http
    configure(service, binding)
    use_principal(client, principal(actions=ACTIONS, scopes=f"{binding.scope_ref},{other.scope_ref}"))
    for selected, label in ((binding, "Owned gateway"), (other, "Foreign gateway secret")):
        response = client.get("/v1/operations/dashboard", params=query(selected))
        assert response.status_code == 200, response.text
        value = response.json()
        instances = [row for group in value["groups"] for row in group["instances"]]
        assert len(instances) == 1 and instances[0]["label"] == label
        assert instances[0]["application_ref"] == selected.scope_ref
        assert instances[0]["status"] == "registered"
        assert instances[0]["status_source"] == "onboarding:platform-catalogue-registration-only"
        assert instances[0]["inventory"] is None and instances[0]["cost"] is None
        assert instances[0]["configuration"] == {} and instances[0]["configuration_digest"] is None
        assert value["fleet"] == value["health"] == [] and value["cost_status"] == "unavailable"


def test_registry_and_control_reads_cannot_union_across_dashboard_workspaces(native_http):
    client, _, _, binding, other = native_http
    user = principal(actions="fleet:read,registry:read,control:read", scopes=f"{binding.scope_ref},{other.scope_ref}")
    user = replace(user, action_scope_refs={
        "fleet:read": frozenset({binding.scope_ref, other.scope_ref}),
        "registry:read": frozenset({binding.scope_ref}), "control:read": frozenset({other.scope_ref}),
    })
    use_principal(client, user)
    first = client.get("/v1/operations/dashboard", params=query(binding)).json()
    second = client.get("/v1/operations/dashboard", params=query(other)).json()
    assert first["groups"][0]["instances"][0]["configuration"] == {}
    assert second["groups"] == [] and "Foreign gateway secret" not in str(second)


@pytest.mark.parametrize("actions", [
    "fleet:read,registry:read", "fleet:read,registry:read,observability:read",
    "fleet:read,registry:read,evidence:query",
])
def test_telemetry_actions_are_independently_required_before_provider_read(native_http, actions):
    client, _, service, binding, _ = native_http
    feed, _, _ = configure(service, binding)
    use_principal(client, principal(actions=actions, scopes=binding.scope_ref))
    response = client.get("/v1/operations/resources/entry:gateway", params=query(binding))
    assert response.status_code == 200
    assert response.json()["spans"] == response.json()["logs"] == []
    assert feed.requests == []


def test_health_permission_is_not_inferred_from_trace_permission(native_http):
    client, _, service, binding, _ = native_http
    configure(service, binding)
    use_principal(client, principal(actions=ACTIONS.replace(",health:read", ""), scopes=binding.scope_ref))
    value = client.get("/v1/operations/resources/entry:gateway", params=query(binding)).json()
    assert value["trace_status"] == "available" and value["spans"]
    assert value["log_status"] == "unavailable" and value["logs"] == []
    assert "Observed application health" not in str(value)


def test_other_workspace_grants_cannot_enable_selected_feed(native_http):
    client, _, service, binding, other = native_http
    feed, _, _ = configure(service, binding)
    user = principal(actions=ACTIONS, scopes=f"{binding.scope_ref},{other.scope_ref}")
    user = replace(user, action_scope_refs={
        "fleet:read": frozenset({binding.scope_ref}), "registry:read": frozenset({binding.scope_ref}),
        "observability:read": frozenset({other.scope_ref}), "evidence:query": frozenset({other.scope_ref}),
        "health:read": frozenset({other.scope_ref}),
    })
    use_principal(client, user)
    result = client.get("/v1/operations/resources/entry:gateway", params=query(binding))
    assert result.status_code == 200 and not result.json()["spans"]
    assert feed.requests == []


def test_denied_workspace_and_unknown_id_are_nondisclosing_before_provider_io(native_http):
    client, _, service, binding, other = native_http
    feed, _, _ = configure(service, binding)
    use_principal(client, principal(actions=ACTIONS, scopes=binding.scope_ref))
    assert client.get("/v1/operations/resources/entry:gateway", params=query(other)).status_code == 403
    unknown = client.get("/v1/operations/resources/provider:approved", params=query(binding))
    assert unknown.status_code == 404 and "provider:approved" not in unknown.text
    assert client.get("/v1/operations/resources/entry:gateway").status_code == 404
    assert feed.requests == []


@pytest.mark.parametrize("field,value", [
    ("application_ref", "application:foreign"), ("scope_ref", "scope:foreign"),
    ("resource_ref", "provider:foreign"), ("source", "source:unapproved"),
    ("payload", {"status": "healthy", "reason_code": "secret", "body": "private-business-output"}),
])
def test_invalid_native_rows_disclose_no_partial_spans_or_private_payload(native_http, field, value):
    client, _, service, binding, _ = native_http
    configure(service, binding, changes=lambda row: row.update({field: deepcopy(value)}) if row["event_type"] == "health" else None)
    use_principal(client, principal(actions=ACTIONS, scopes=binding.scope_ref))
    response = client.get("/v1/operations/resources/entry:gateway", params=query(binding))
    assert response.status_code == 200
    assert response.json()["spans"] == response.json()["logs"] == []
    assert "private-business-output" not in response.text and "source:unapproved" not in response.text
    assert response.json()["trace_status"] == response.json()["log_status"] == "unavailable"


def test_unapproved_physical_resource_fails_before_native_query(native_http):
    client, _, service, binding, _ = native_http
    feed, _, _ = configure(service, binding)
    entry = service.repository.get(binding.scope_ref, ENTRY_KIND, "entry:gateway", RegisteredService)
    changed = entry.model_copy(update={"revision": entry.revision + 1,
        "service": entry.service.model_copy(update={"provider_binding_ref": "provider:not-approved"})})
    service.repository.replace(binding.scope_ref, ENTRY_KIND, entry.ref, changed, entry.revision)
    use_principal(client, principal(actions=ACTIONS, scopes=binding.scope_ref))
    value = client.get("/v1/operations/resources/entry:gateway", params=query(binding)).json()
    assert not value["spans"] and not value["logs"]
    assert feed.requests == []


def test_adapter_binding_is_revalidated_even_for_model_instances(native_http):
    client, _, service, binding, _ = native_http
    configure(service, binding)
    now = utc_now()
    foreign = ResourceTelemetry(resource_ref="provider:approved", application_ref=binding.scope_ref,
        environment=binding.environment, source="source:closed", observed_at=now,
        reason="Controlled closed adapter output.",
        trace_status="available", spans=(TraceSpan(trace_ref="trace:one", span_ref="span:one",
            resource_ref="provider:approved", application_ref=binding.scope_ref, environment=binding.environment,
            operation="tool.invoke", started_at=now, ended_at=now, status="ok", source="source:closed"),))
    foreign = foreign.model_copy(update={"spans": (foreign.spans[0].model_copy(update={"application_ref": "scope:foreign"}),)})
    service.consumer_telemetry_provider = SimpleNamespace(
        select_resource=lambda **_: "provider:approved", query=lambda **_: foreign)
    use_principal(client, principal(actions=ACTIONS, scopes=binding.scope_ref))
    value = client.get("/v1/operations/resources/entry:gateway", params=query(binding)).json()
    assert not value["spans"] and "scope:foreign" not in str(value)
