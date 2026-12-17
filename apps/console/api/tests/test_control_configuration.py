"""Owner configuration, exact certification binding and scoped IdP evidence."""
from copy import deepcopy

import pytest
from fastapi import HTTPException
from fastapi.testclient import TestClient

from apps.console.api.tests.aws_shapes import shaped
from aigp_console_api import assistant, control_configuration, enterprise, operations
from aigp_console_api.adoption import apply_adoption_bundle
from aigp_console_api.contracts import ConsoleJob, JobState, ReleaseCandidate, utc_now
from aigp_console_api.main import create_app
from aigp_console_api.operations_contracts import AssistantRequest
from aigp_console_api.providers.aws.identity_directory import CognitoIdentityDirectory
from aigp_console_api.providers.aws.reference import adoption_factory
from aigp_console_api.state import ConsoleState

APP = "application:reference"
ENV = "environment:reference"
HEADERS = {"X-AIGP-Subject": "actor:test", "X-AIGP-Actions": "*", "X-AIGP-Scopes": "*"}


@pytest.fixture
def configured(monkeypatch):
    monkeypatch.setenv("AIGP_CONSOLE_AUTH_MODE", "development")
    monkeypatch.delenv("AIGP_CONSOLE_ADOPTION_FACTORY", raising=False)
    monkeypatch.delenv("AIGP_CONSOLE_IDENTITY_DIRECTORY_ENABLED", raising=False)
    monkeypatch.delenv("AIGP_CONSOLE_IDENTITY_DIRECTORY_FACTORY", raising=False)
    state = ConsoleState()
    apply_adoption_bundle(state, adoption_factory())
    return state, TestClient(create_app(state))


def apply(client, capability, configuration, *, expected_version=0, digest=None, headers=HEADERS):
    digest = digest or client.get(f"/v1/control/configurations?application_ref={APP}", headers=HEADERS).json()["governance_digest"]
    return client.put(f"/v1/control/configurations/{capability}?application_ref={APP}", headers=headers,
        json={"expected_version": expected_version, "expected_governance_digest": digest, "configuration": configuration})


def test_exact_owner_schemas_gateway_and_binding_details(configured):
    state, client = configured
    payload = client.get(f"/v1/control/configurations?application_ref={APP}", headers=HEADERS).json()
    entries = {entry["capability"]: entry for entry in payload["entries"]}
    assert len(entries) == 29
    assert entries["gateway"]["schema_name"] == "BaseGatewayConfig"
    assert entries["gateway"]["status"] == "not-configured"
    assert entries["contracts"]["profile_refs"] == ["contracts:reference@1"]
    assert entries["contracts"]["configuration"] is None
    required = {field["name"] for field in entries["contracts"]["fields"] if field["required"]}
    assert required == {"name", "kind", "source", "target"}
    assert all(entry["configuration_schema"]["properties"] for entry in entries.values())
    assert payload["configuration_digest"] is None
    dashboard = operations.dashboard(state, None, "control:read", lambda *args: True, (), APP, ENV)
    contract = next(item for group in dashboard.groups for item in group.instances if item.capability == "contracts")
    assert contract.configuration["profile_ref"] == "contracts:reference@1"
    assert contract.configuration["enterprise_governance_digest"] == payload["governance_digest"]
    assert contract.provider is None and contract.observed_at is None
    assert contract.configuration["owner_configuration_status"] == "not-recorded"


def test_apply_roundtrip_versions_inheritance_and_immutable_ci_snapshot(configured):
    state, client = configured
    before = enterprise.governance(state, APP)
    result = apply(client, "gateway", {"enabled": False, "target_requests_per_minute": 42})
    assert result.status_code == 200
    after = enterprise.governance(state, APP)
    assert before.controls == after.controls
    assert after.version == before.version + 1 and after.digest != before.digest
    gateway = next(entry for entry in result.json()["entries"] if entry["capability"] == "gateway")
    assert gateway["version"] == 1 and gateway["configuration"]["target_requests_per_minute"] == 42
    assert gateway["apply_status"] == "recorded-for-certification"
    system = state.systems["system:reference"]
    state.configured_build_choices.clear()
    snapshot = operations.ci_setup_detail(state, system)
    assert snapshot["owner_configuration_digest"] == after.configuration_digest
    assert snapshot["owner_configurations"]["gateway"]["configuration"]["target_requests_per_minute"] == 42
    frozen = deepcopy(snapshot)
    assert apply(client, "gateway", {"enabled": False, "target_requests_per_minute": 60}, expected_version=1).status_code == 200
    assert snapshot == frozen
    assert snapshot != operations.ci_setup_detail(state, system)


@pytest.mark.parametrize("configuration", [
    {"target_requests_per_minute": -1},
    {"unsupported_typo": True},
    {"client_secret": "do-not-store"},
    {"request_interceptor_arn": "arn:example", "metadata": {"password": "secret"}},
])
def test_invalid_owner_configuration_rejected_without_changes(configured, configuration):
    state, client = configured
    before = enterprise.governance(state, APP)
    assert apply(client, "gateway", configuration).status_code == 422
    assert enterprise.governance(state, APP) == before and not state.control_configurations


def test_owner_apply_rejects_stale_fences_and_builder_mutation(configured, monkeypatch):
    state, client = configured
    before = enterprise.governance(state, APP)
    assert apply(client, "gateway", {}).status_code == 200
    assert apply(client, "gateway", {}, digest=before.digest).status_code == 409
    assert apply(client, "gateway", {}).status_code == 409
    headers = {**HEADERS, "X-AIGP-Actions": "governance:read,build:edit"}
    assert apply(client, "context", {}, headers=headers).status_code == 403
    monkeypatch.setenv("AIGP_CONSOLE_GROUP_SCOPES", '{"private-human-operators":["application:reference"]}')
    monkeypatch.setenv("AIGP_CONSOLE_ROLE_ACTIONS", '{"private-human-operators":["execute:approve"]}')
    result = client.get(f"/v1/control/configurations?application_ref={APP}", headers=headers)
    assert result.status_code == 200
    assert result.json()["identity"]["provider_kind"] == "restricted"
    assert result.json()["identity"]["groups"] == []
    assert result.json()["identity"]["issuer"] is None
    assert "private-human-operators" not in result.text
    assert client.get(f"/v1/control/configurations?application_ref={APP}",
        headers={**HEADERS, "X-AIGP-Scopes": "application:foreign"}).status_code == 403


def test_apply_blocks_inflight_ci_and_old_candidates_require_recertification(configured):
    state, client = configured
    system = state.systems["system:reference"]
    candidate = ReleaseCandidate(candidate_ref="candidate:old", release_id="release:old",
        system_ref=system.system_ref, system_digest=system.digest,
        control_profile_ref=system.control_profile_ref, control_profile_digest=system.control_profile_digest,
        source_revision="commit:test", signature_ref="signature:test", ci_profile_ref="ci:reference@1",
        state="certified", evidence_refs=(), created_at=utc_now(), governance_digest=enterprise.governance(state, APP).digest)
    state.candidates[candidate.candidate_ref] = candidate
    enterprise.assert_candidate_governance(state, candidate.candidate_ref)
    stamp = utc_now()
    state.jobs["job:ci"] = ConsoleJob(job_ref="job:ci", kind="ci", state=JobState.QUEUED,
        requested_by_ref="actor:test", scope_ref=APP, journey_ref="journey:ci", created_at=stamp, updated_at=stamp)
    assert apply(client, "context", {}).status_code == 409
    state.jobs.clear()
    assert apply(client, "context", {}).status_code == 200
    with pytest.raises(HTTPException, match=""):
        enterprise.assert_candidate_governance(state, candidate.candidate_ref)


def test_certification_owner_digest_and_snapshot_tamper_rejected(configured):
    state, client = configured
    assert apply(client, "gateway", {"enabled": False}).status_code == 200
    snapshot = control_configuration.certification_configuration(state, APP)
    control_configuration.validate_certification_configuration(snapshot["owner_configurations"], snapshot["owner_configuration_digest"], APP)
    tampered = deepcopy(snapshot["owner_configurations"])
    tampered["gateway"]["configuration"]["enabled"] = True
    with pytest.raises(ValueError):
        control_configuration.validate_certification_configuration(tampered, snapshot["owner_configuration_digest"], APP)
    tampered = deepcopy(snapshot["owner_configurations"])
    tampered["gateway"]["application_ref"] = "application:foreign"
    with pytest.raises(ValueError):
        control_configuration.validate_certification_configuration(tampered, snapshot["owner_configuration_digest"], APP)
    with pytest.raises(ValueError):
        control_configuration.validate_certification_configuration(snapshot["owner_configurations"], "sha256:" + "0" * 64, APP)


def test_owner_set_fields_canonicalize_without_reordering_lists(configured):
    state, client = configured
    payload = {"ref": {"alias": "enterprise"}, "owner_ref": "team:knowledge", "classification": "internal",
        "tenancy_profile": "metadata_partitioned", "allowed_purposes": ["support", "analytics"],
        "required_capabilities": ["streaming", "filters", "reranking"], "required_filter_keys": ["tenant", "purpose"]}
    assert apply(client, "rag", payload).status_code == 200
    record = state.control_configurations[control_configuration.configuration_key(APP, "rag")]
    assert record.configuration["required_capabilities"] == ["filters", "reranking", "streaming"]
    assert record.configuration["required_filter_keys"] == ["purpose", "tenant"]
    assert record.configuration["allowed_purposes"] == ["support", "analytics"]
    reversed_sets = {**payload, "required_capabilities": list(reversed(payload["required_capabilities"])),
        "required_filter_keys": list(reversed(payload["required_filter_keys"]))}
    assert apply(client, "rag", reversed_sets, expected_version=1).status_code == 200
    assert state.control_configurations[control_configuration.configuration_key(APP, "rag")].digest == record.digest
    inputs = control_configuration.certification_configuration(state, APP)
    control_configuration.validate_certification_configuration(inputs["owner_configurations"], inputs["owner_configuration_digest"], APP)


def test_helper_exact_owner_schema_and_guarded_proposals(configured):
    state, client = configured
    request = AssistantRequest(section="control", application_ref=APP, control_mode="enterprise",
        control_capability="gateway", message="Set the shared gateway rate limit")
    context = assistant.assistant_context(state, request)
    assert context["configuration_schema"]["properties"]["target_requests_per_minute"]["exclusiveMinimum"] == 0
    assert context["gateway_spine"]["required_for_invocation_profile"] is True
    assert context["gateway_spine"]["required_by_sdk_core"] is False
    proposal = assistant.AssistantResponse(summary="Review quota intent", recommendations=(),
        proposed_configuration={"target_requests_per_minute": 60})
    assert assistant.safe_patch(proposal, context) == {"target_requests_per_minute": 60}
    with pytest.raises(ValueError):
        assistant.safe_patch(proposal.model_copy(update={"proposed_configuration": {"role_actions": {"Admin": ["*"]}}}), context)
    build = assistant.assistant_context(state, AssistantRequest(section="build", application_ref=APP,
        system_ref="system:reference", message="Explain my topology"))
    assert build["composition_contract"]["agents"][0]["capability_refs"] == ["tool:sha256@1"]
    assert build["composition_contract"]["entry_boundaries"] == state.systems["system:reference"].entry_boundaries


@shaped("cognito-idp")
class DirectoryClient:
    def __init__(self):
        self.groups = []

    def describe_user_pool(self, **kwargs):
        return {"UserPool": {"Id": kwargs["UserPoolId"], "Name": "Existing shared pool", "MfaConfiguration": "OPTIONAL",
            "AdminCreateUserConfig": {"AllowAdminCreateUserOnly": True}}}

    def describe_user_pool_client(self, **kwargs):
        return {"UserPoolClient": {"UserPoolId": kwargs["UserPoolId"], "ClientId": kwargs["ClientId"],
            "ClientName": "AIGP", "ClientSecret": "must-never-return", "CallbackURLs": ["https://console.example/auth"],
            "SupportedIdentityProviders": ["Enterprise"]}}

    def list_identity_providers(self, **kwargs):
        return {"Providers": [{"ProviderName": "Enterprise", "ProviderType": "OIDC", "ProviderDetails": {"client_secret": "hidden"}},
            {"ProviderName": "COA-only-provider", "ProviderType": "SAML"}]}

    def list_users_in_group(self, **kwargs):
        self.groups.append(kwargs["GroupName"])
        return {"Users": [{"Username": "person:aigp", "Enabled": True, "UserStatus": "CONFIRMED",
            "Attributes": [{"Name": "email", "Value": "private@example.com"}]}]}


def test_cognito_directory_exact_assigned_groups_clients_and_no_secrets(monkeypatch):
    monkeypatch.setenv("AIGP_CONSOLE_AUTH_MODE", "oidc")
    monkeypatch.setenv("AIGP_CONSOLE_IDENTITY_PROVIDER", "cognito")
    monkeypatch.setenv("AIGP_CONSOLE_JWT_ISSUER", "https://cognito-idp.us-west-2.amazonaws.com/us-west-2_example")
    monkeypatch.setenv("AIGP_CONSOLE_JWT_AUDIENCE", "client:aigp")
    monkeypatch.setenv("AIGP_CONSOLE_GROUP_SCOPES", '{"AIGP-Admin":["application:reference","environment:reference","application:foreign"],"COA-Only":["application:foreign"]}')
    monkeypatch.setenv("AIGP_CONSOLE_ROLE_ACTIONS", '{"AIGP-Admin":["control:read","governance:manage"],"COA-Only":["*"]}')
    client = DirectoryClient()
    result = control_configuration.identity_configuration(APP, environment_ref=ENV, directory=True,
        provider=CognitoIdentityDirectory(client))
    assert result.directory_status == "available" and result.observed_at is not None
    assert client.groups == ["AIGP-Admin"]
    assert result.groups[0].scope_refs == (APP, ENV)
    assert result.groups[0].users[0].user_ref == "person:aigp" and result.groups[0].membership_complete
    assert result.management_status == "external-identity-administrator"
    assert result.identity_providers == ({"ProviderName": "Enterprise", "ProviderType": "OIDC"},)
    payload = result.model_dump_json()
    assert "must-never-return" not in payload and "private@example.com" not in payload and "client_secret" not in payload


def test_directory_port_cannot_broaden_verified_identity(monkeypatch):
    monkeypatch.setenv("AIGP_CONSOLE_GROUP_SCOPES", '{"AIGP-Admin":["application:reference"]}')
    class Evil:
        def query(self, *, application_ref, configuration):
            return configuration.model_copy(update={"issuer": "https://foreign.example", "directory_status": "available", "observed_at": utc_now()})
    result = control_configuration.identity_configuration(APP, directory=True, provider=Evil())
    assert result.directory_status == "unavailable" and not result.groups[0].users


def directory_fixture():
    from aigp_console_api.control_configuration_contracts import (
        IdentityConfiguration,
        IdentityDirectoryGroup,
    )
    return IdentityConfiguration(provider_kind="cognito",
        issuer="https://cognito-idp.us-west-2.amazonaws.com/us-west-2_example",
        client_ids=("client:aigp",), scope_claim="aigp:scope_refs", directory_status="not-configured",
        directory_reason="Fixture", source="fixture",
        groups=(IdentityDirectoryGroup(group_ref="AIGP-Admin", actions=("control:read",), scope_refs=(APP, ENV)),))


def test_cognito_assigned_external_provider_metadata_paginates_without_foreign_leaks():
    class Paged(DirectoryClient):
        def __init__(self):
            super().__init__()
            self.pages = []
        def list_identity_providers(self, **kwargs):
            self.pages.append(kwargs.get("NextToken"))
            if not kwargs.get("NextToken"):
                return {"Providers": [{"ProviderName": "COA-only", "ProviderType": "SAML"}], "NextToken": "next-page"}
            assert kwargs["NextToken"] == "next-page"
            return {"Providers": [{"ProviderName": "Enterprise", "ProviderType": "OIDC"}]}
    client = Paged()
    result = CognitoIdentityDirectory(client).query(application_ref=APP, configuration=directory_fixture())
    assert client.pages == [None, "next-page"]
    assert result.identity_providers == ({"ProviderName": "Enterprise", "ProviderType": "OIDC"},)
    assert "COA-only" not in result.model_dump_json()


def test_cognito_missing_provider_metadata_stops_at_query_bound_and_reports_unavailable():
    class Missing(DirectoryClient):
        def __init__(self):
            super().__init__()
            self.pages = 0
        def list_identity_providers(self, **kwargs):
            self.pages += 1
            return {"Providers": [{"ProviderName": f"COA-only-{self.pages}", "ProviderType": "SAML"}], "NextToken": f"page-{self.pages}"}
    client = Missing()
    with pytest.raises(ValueError, match="pagination limit"):
        CognitoIdentityDirectory(client).query(application_ref=APP, configuration=directory_fixture())
    assert client.pages == 2
    assert client.groups == []


def test_cognito_native_client_never_enumerates_external_identity_providers():
    class Native(DirectoryClient):
        def describe_user_pool_client(self, **kwargs):
            item = super().describe_user_pool_client(**kwargs)
            item["UserPoolClient"]["SupportedIdentityProviders"] = ["COGNITO"]
            return item
        def list_identity_providers(self, **kwargs):
            raise AssertionError("Native Cognito client does not need external provider enumeration")
    result = CognitoIdentityDirectory(Native()).query(application_ref=APP, configuration=directory_fixture())
    assert result.directory_status == "available" and result.identity_providers == ()


def test_cognito_group_memberships_report_truncation_and_stop_at_two_pages():
    class ManyMembers(DirectoryClient):
        def list_users_in_group(self, **kwargs):
            self.groups.append(kwargs["GroupName"])
            assert kwargs["Limit"] == 60 and kwargs["GroupName"] == "AIGP-Admin"
            return {"Users": [{"Username": f"person:{len(self.groups)}", "Enabled": True, "UserStatus": "CONFIRMED"}],
                "NextToken": "more-members"}
    client = ManyMembers()
    result = CognitoIdentityDirectory(client).query(application_ref=APP, configuration=directory_fixture())
    assert len(client.groups) == 2 and len(result.groups[0].users) == 2
    assert result.groups[0].membership_complete is False


def test_cognito_rejects_excessive_bindings_and_wrong_pool_before_directory_reads():
    client = DirectoryClient()
    with pytest.raises(ValueError, match="bounded client"):
        CognitoIdentityDirectory(client).query(application_ref=APP,
            configuration=directory_fixture().model_copy(update={"client_ids": tuple(f"client:{index}" for index in range(11))}))
    class WrongPool(DirectoryClient):
        def describe_user_pool(self, **kwargs):
            return {"UserPool": {"Id": "foreign-pool", "Name": "Foreign"}}
    with pytest.raises(ValueError, match="configured issuer"):
        CognitoIdentityDirectory(WrongPool()).query(application_ref=APP, configuration=directory_fixture())
    with pytest.raises(ValueError, match="authorized application"):
        CognitoIdentityDirectory(client).query(application_ref="application:foreign", configuration=directory_fixture())
    assert client.groups == []
