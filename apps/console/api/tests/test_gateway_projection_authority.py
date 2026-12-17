"""Observer containment preserves immutable producers and exact application authority."""
from __future__ import annotations

from copy import deepcopy

import pytest

from apps.console.api.tests.test_approved_application_onboarding import native_fixture
from apps.console.api.tests.test_platform_registration import config as registration_config
from apps.console.api.tests.test_shared_gateway import config as gateway_config
from aigp_console_api.providers.aws.platform_onboarding import AwsPlatformConfiguration
from aigp_console_api.providers.aws.shared_gateway_configuration import SharedGatewayConfiguration


def configuration():
    gateway = SharedGatewayConfiguration.model_validate(gateway_config())
    base = registration_config().profiles[0]
    profiles, runtimes = [], []
    for index, client in enumerate(gateway.clients):
        profile = base.model_dump(mode="json")
        profile["allocation_policy"].update(
            policy_ref="allocation-policy:" + client.scope_ref,
            application_ref=client.application_ref, environment=client.environment, scope_ref=client.scope_ref,
        )
        profiles.append(profile)
        runtimes.append({
            "binding_ref": "target:" + client.client_id,
            "application_ref": client.application_ref, "environment": client.environment, "scope_ref": client.scope_ref,
            "qualified_function_arn": f"arn:aws:lambda:us-west-2:123456789012:function:controlled-runtime-{index}:1",
            "code_sha256": "A" * 43 + "=", "configuration_digest": "sha256:" + "1" * 64,
            "owner_ref": "owner:controlled-local",
        })
    return {
        "profiles": profiles, "shared_gateway": gateway.model_dump(mode="json"),
        "consumer_projection_bindings": [client.projection.model_dump(mode="json") for client in gateway.clients],
        "lambda_runtime_bindings": runtimes,
    }


def test_exact_existing_reader_remains_compatible():
    value = configuration()
    parsed = AwsPlatformConfiguration.model_validate(value)
    assert parsed.consumer_projection_bindings[0] == parsed.shared_gateway.clients[0].projection


def test_reader_adds_only_its_bound_client_runtime_without_mutating_producer():
    value = configuration()
    producer_before = deepcopy(value["shared_gateway"])
    value["consumer_projection_bindings"][0]["resource_refs"].extend([
        value["lambda_runtime_bindings"][0]["binding_ref"],
        value["lambda_runtime_bindings"][0]["qualified_function_arn"],
    ])
    parsed = AwsPlatformConfiguration.model_validate(value)
    assert parsed.shared_gateway.model_dump(mode="json") == producer_before
    assert len(parsed.consumer_projection_bindings[0].resource_refs) == 3
    assert parsed.shared_gateway.clients[0].projection.resource_refs == (producer_before["gateway_arn"],)


def test_native_application_target_is_explicit_reader_authority_only_in_its_scope():
    # Reuse actual typed native host fixtures with authentic local source signatures.
    # No provider call, consumer import or application dispatch is performed.
    *_, sources = native_fixture(import_source=False)
    value = configuration()
    value["profiles"] = registration_config().model_dump(mode="json")["profiles"]
    value["application_adapters"] = [approved.model_dump(mode="json") for approved, _ in sources]
    value["lambda_runtime_bindings"] = []
    for client, feed, profile in zip(value["shared_gateway"]["clients"],
                                    value["consumer_projection_bindings"], value["profiles"], strict=True):
        policy = profile["allocation_policy"]
        for row in (client, client["projection"], feed):
            row.update(application_ref=policy["application_ref"], environment=policy["environment"],
                       scope_ref=policy["scope_ref"])
        client["allocation"].update(application=policy["application_ref"], environment=policy["environment"])
    target = sources[0][0].target_binding_ref
    value["consumer_projection_bindings"][0]["resource_refs"].append(target)
    assert target in AwsPlatformConfiguration.model_validate(value).consumer_projection_bindings[0].resource_refs
    value["consumer_projection_bindings"][0]["resource_refs"].append(sources[1][0].target_binding_ref)
    with pytest.raises(ValueError, match="same-scope runtime authority"):
        AwsPlatformConfiguration.model_validate(value)


@pytest.mark.parametrize("field,value", [
    ("binding_ref", "projection:unreviewed"),
    ("application_ref", "application:beta"),
    ("environment", "environment:another"),
    ("scope_ref", "scope:beta"),
    ("table_arn", "arn:aws:dynamodb:us-west-2:123456789012:table/other-projection"),
    ("partition_key_name", "tenant_key"),
    ("sort_key_name", "event_key"),
    ("partition_value", "scope:beta"),
    ("permitted_sources", ["aws:shared-gateway", "aws:unreviewed"]),
    ("permitted_cost_kinds", ["priced-usage", "billed"]),
    ("permitted_operations", ["tools.call"]),
    ("freshness_seconds", 600),
    ("maximum_pages", 8),
    ("page_size", 250),
])
def test_observer_cannot_change_any_non_resource_authority(field, value):
    data = configuration()
    data["consumer_projection_bindings"][0][field] = value
    with pytest.raises(ValueError):
        AwsPlatformConfiguration.model_validate(data)


@pytest.mark.parametrize("ref", [
    "target:beta", "target:unreviewed", "*", "target:alpha*", "target:alpha?",
    '{"token":"private-content"}', "target:alpha\n", "target:alpha secret",
])
def test_extra_reader_resource_requires_literal_same_scope_runtime_binding(ref):
    value = configuration()
    value["consumer_projection_bindings"][0]["resource_refs"].append(ref)
    with pytest.raises(ValueError, match="same-scope runtime authority"):
        AwsPlatformConfiguration.model_validate(value)


def test_reader_cannot_drop_the_accounting_producer_resource():
    value = configuration()
    value["consumer_projection_bindings"][0]["resource_refs"] = ["target:alpha"]
    with pytest.raises(ValueError, match="same-scope runtime authority"):
        AwsPlatformConfiguration.model_validate(value)


def test_wildcard_or_payload_runtime_declaration_cannot_authorize_a_reader():
    value = configuration()
    value["lambda_runtime_bindings"][0]["binding_ref"] = '{"token":"private-content"}'
    value["consumer_projection_bindings"][0]["resource_refs"].append('{"token":"private-content"}')
    with pytest.raises(ValueError, match="same-scope runtime authority"):
        AwsPlatformConfiguration.model_validate(value)
