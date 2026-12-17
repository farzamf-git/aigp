"""Measured consumer projection authorization, binding and disclosure contracts."""
from dataclasses import replace
from datetime import timedelta
from types import SimpleNamespace

import pytest

from apps.console.api.tests.test_enterprise_insights_http import native_http as native_http_fixture
from apps.console.api.tests.test_enterprise_insights_http import query, use_principal
from apps.console.api.tests.test_onboarding_lifecycle import principal
from aigp_console_api.contracts import utc_now
from aigp_console_api.enterprise_insights_contracts import (
    ConsumerHealthObservation,
    ConsumerOperationalEvidence,
    ConsumerOperationalMetric,
)


@pytest.fixture
def native_http(monkeypatch):
    return native_http_fixture.__wrapped__(monkeypatch)


def evidence(binding, **changes):
    now = utc_now() - timedelta(seconds=5)
    common = dict(application_ref=binding.scope_ref, canonical_application_ref=binding.application_ref,
        environment=binding.environment, authority_scope_ref=binding.scope_ref, resource_ref="resource:consumer",
        source="source:approved", observed_at=now, expires_at=now + timedelta(seconds=300),
        evidence_class="provider-live", billing_class="application-usage", status="fresh", release_ref="release:one")
    common.update(changes)
    return ConsumerOperationalEvidence(application_ref=binding.scope_ref, environment=binding.environment,
        metrics=(ConsumerOperationalMetric(measurement_ref="measurement:requests", metric="requests", value="7",
            unit="Count", statistic="Sum", window_start=common["observed_at"]-timedelta(minutes=5), window_end=common["observed_at"],
            coverage="complete", **common),),
        health=(ConsumerHealthObservation(observation_ref="health:one", health="healthy", reason_code="READY", **common),),
        source="source:approved")


def configure(service, result):
    calls = []
    def query_provider(**kwargs):
        calls.append(kwargs)
        return result(kwargs) if callable(result) else result
    service.consumer_observation_provider = SimpleNamespace(query=query_provider)
    return calls


@pytest.mark.parametrize("actions", ["fleet:read", "fleet:read,health:read", "fleet:read,observability:read", "control:read,health:read,observability:read"])
def test_requires_both_exact_operational_grants_before_provider_read(native_http, actions):
    client, _, service, binding, _ = native_http
    calls = configure(service, evidence(binding))
    use_principal(client, principal(actions=actions, scopes=binding.scope_ref))
    response = client.get("/v1/operations/insights", params=query(binding))
    assert response.status_code == 200, response.text
    assert response.json()["consumer_operation_status"] == "not-authorized"
    assert response.json()["consumer_operations"] == []
    assert calls == []


def test_two_authorized_applications_are_queried_independently_and_subset_cannot_disclose_the_other(native_http):
    client, _, service, binding, other = native_http
    bindings = {item.scope_ref: item for item in (binding, other)}
    calls = configure(service, lambda kwargs: evidence(bindings[kwargs["application_ref"]]))
    actions = "fleet:read,health:read,observability:read"
    use_principal(client, principal(actions=actions, scopes=binding.scope_ref+","+other.scope_ref))
    for selected in (binding, other):
        response = client.get("/v1/operations/insights", params=query(selected))
        assert response.status_code == 200, response.text
        value = response.json()
        assert value["consumer_operation_status"] == "available"
        observed = value["consumer_operations"][0]
        assert all(row["canonical_application_ref"] == selected.application_ref
                   and row["authority_scope_ref"] == selected.scope_ref for row in (*observed["metrics"], *observed["health"]))
        assert observed["metrics"][0]["metric"] == "requests"
    assert calls == [{"application_ref": item.scope_ref, "environment": item.environment, "limit": 250} for item in (binding, other)]
    calls.clear()
    use_principal(client, principal(actions=actions, scopes=binding.scope_ref))
    assert client.get("/v1/operations/insights", params=query(other)).status_code == 403
    assert calls == []


@pytest.mark.parametrize("field", ["application_ref", "canonical_application_ref", "environment", "authority_scope_ref"])
def test_foreign_nested_coordinates_fail_closed_without_disclosing_payload(native_http, field):
    client, _, service, binding, _ = native_http
    bad = evidence(binding, **{field: "foreign:secret-private-identifier"})
    configure(service, bad)
    use_principal(client, principal(actions="fleet:read,health:read,observability:read", scopes=binding.scope_ref))
    response = client.get("/v1/operations/insights", params=query(binding))
    assert response.status_code == 503
    assert "secret-private" not in response.text
    assert "resource:consumer" not in response.text


def test_expired_health_and_measurements_are_preserved_as_stale_never_current(native_http):
    client, _, service, binding, _ = native_http
    stale = evidence(binding, observed_at=utc_now()-timedelta(minutes=10), expires_at=utc_now()-timedelta(minutes=5))
    # Adapt the historical metric window to precede its observation.
    stale = stale.model_copy(update={"metrics": (stale.metrics[0].model_copy(update={
        "window_start": stale.metrics[0].observed_at-timedelta(minutes=5), "window_end": stale.metrics[0].observed_at}),)})
    configure(service, stale)
    use_principal(client, principal(actions="fleet:read,health:read,observability:read", scopes=binding.scope_ref))
    response = client.get("/v1/operations/insights", params=query(binding))
    assert response.status_code == 200, response.text
    value = response.json()["consumer_operations"][0]
    assert value["metrics"][0]["status"] == value["health"][0]["status"] == "stale"


def test_unsupported_provider_and_provider_exception_have_safe_explicit_availability(native_http):
    client, _, service, binding, _ = native_http
    use_principal(client, principal(actions="fleet:read,health:read,observability:read", scopes=binding.scope_ref))
    service.consumer_observation_provider = None
    assert client.get("/v1/operations/insights", params=query(binding)).json()["consumer_operation_status"] == "not-configured"
    def unavailable(_):
        raise RuntimeError("secret-token-and-private-provider-payload")
    configure(service, unavailable)
    response = client.get("/v1/operations/insights", params=query(binding))
    assert response.status_code == 200
    assert response.json()["consumer_operations"] == []
    assert response.json()["consumer_operation_status"] == "unavailable"
    assert "secret-token" not in response.text


def test_future_observation_fails_closed_and_controlled_canary_is_never_relabelled(native_http):
    client, _, service, binding, _ = native_http
    value = evidence(binding, evidence_class="local-deterministic", billing_class="validation-canary")
    configure(service, value)
    use_principal(client, principal(actions="fleet:read,health:read,observability:read", scopes=binding.scope_ref))
    result = client.get("/v1/operations/insights", params=query(binding)).json()["consumer_operations"][0]
    assert result["health"][0]["evidence_class"] == "local-deterministic"
    assert result["health"][0]["billing_class"] == "validation-canary"
    now = utc_now() + timedelta(seconds=60)
    future = evidence(binding, observed_at=now, expires_at=now+timedelta(seconds=300))
    configure(service, future)
    assert client.get("/v1/operations/insights", params=query(binding)).status_code == 503


def test_other_action_scope_grant_does_not_authorize_this_workspace_projection(native_http):
    client, _, service, binding, other = native_http
    calls = configure(service, evidence(binding))
    user = principal(actions="fleet:read,health:read,observability:read", scopes=binding.scope_ref+","+other.scope_ref)
    user = replace(user, action_scope_refs={"fleet:read": frozenset((binding.scope_ref,)),
        "health:read": frozenset((other.scope_ref,)), "observability:read": frozenset((binding.scope_ref,))})
    use_principal(client, user)
    response = client.get("/v1/operations/insights", params=query(binding))
    assert response.status_code == 200
    assert response.json()["consumer_operations"] == []
    assert response.json()["consumer_operation_status"] == "not-authorized"
    assert calls == []


@pytest.mark.parametrize("changes", [{"value": "1.5"}, {"expires_at": utc_now()+timedelta(days=30)},
                                     {"coverage": "invented"}])
def test_unvalidated_adapter_model_copies_are_rechecked_before_projection(native_http, changes):
    client, _, service, binding, _ = native_http
    value = evidence(binding)
    invalid = value.model_copy(update={"metrics": (value.metrics[0].model_copy(update=changes),)})
    configure(service, invalid)
    use_principal(client, principal(actions="fleet:read,health:read,observability:read", scopes=binding.scope_ref))
    response = client.get("/v1/operations/insights", params=query(binding))
    assert response.status_code == 200
    assert response.json()["consumer_operations"] == []
    assert response.json()["consumer_operation_status"] == "unavailable"
