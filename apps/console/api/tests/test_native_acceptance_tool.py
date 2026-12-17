"""Controlled acceptance-runner probes; native certification requires its live run."""
from __future__ import annotations

import io
import json
from datetime import timedelta
from types import SimpleNamespace

import httpx
import pytest
from fastapi import HTTPException, Request
from fastapi.testclient import TestClient

from agentic_harness.shared.identity import PrincipalIdentity, PrincipalType
from apps.console.api.tests.aws_shapes import shaped
from apps.console.infra.tools.native_acceptance import (
    ADMIN_ACTIONS,
    DOMAIN,
    ENVIRONMENT,
    MARKER,
    ORGANISATION,
    READ_ACTIONS,
    HostedAcceptance,
    NativeAcceptance,
    coordinates,
    prepare,
    private_read,
    private_write,
    validation_template,
)
from aigp_console_api.auth import ConsolePrincipal, resolve_principal
from aigp_console_api.contracts import utc_now
from aigp_console_api.onboarding import service as service_module
from aigp_console_api.onboarding.executor import OnboardingExecutor
from aigp_console_api.onboarding.observation_contracts import RuntimeInfrastructureEvidence
from aigp_console_api.onboarding.platform import PlatformRegistrationComposition
from aigp_console_api.onboarding.service import OnboardingService
from aigp_console_api.onboarding_repository import MemoryOnboardingRepository
from aigp_console_api.providers.aws.platform_onboarding import validate_configuration
from aigp_console_api.state import ConsoleState


@pytest.fixture
def native(tmp_path):
    directory = tmp_path/"private-run"
    setting = prepare(directory, account="123456789012", region="us-west-2",
        pool="us-east-1_TEST", client="test-client", bucket="private-bucket",
        outputs=tmp_path/"outputs.json", source_revision="a"*40, url="https://console.example")
    value = NativeAcceptance.__new__(NativeAcceptance)
    value.directory, value.settings = directory, setting
    value.resources = private_read(directory/"resources.json")
    value.resources["runtime_bindings"] = [{
        **coordinates(letter), "binding_ref": f"runtime-observation:validation-{letter}",
        "qualified_function_arn": f"arn:aws:lambda:us-west-2:123456789012:function:validation-{letter}:1",
        "code_sha256": "a"*43+"=", "configuration_digest": "sha256:"+"1"*64,
        "owner_ref": f"owner:validation-{letter}", "freshness_seconds": 300, "metric_window_seconds": 3600,
    } for letter in ("a", "b")]
    private_write(directory/"actor-usernames.json", {"a"*64: "private-native-owner"})
    value.prepare_configuration()
    return value


def test_preparation_artifacts_are_private_and_template_is_bounded_without_public_ingress(native):
    assert native.directory.stat().st_mode & 0o077 == 0
    assert all(path.stat().st_mode & 0o077 == 0 for path in native.directory.iterdir())
    template = private_read(native.directory/"validation-template.json")
    assert template == validation_template(native.settings["run"])
    assert len(template["Resources"]) == 7
    assert all(row["Type"] in {"AWS::Lambda::Function", "AWS::Lambda::Version",
                               "AWS::IAM::Role", "AWS::Logs::LogGroup"}
               for row in template["Resources"].values())
    statements = template["Resources"]["LoggingRole"]["Properties"]["Policies"][0]["PolicyDocument"]["Statement"]
    assert statements[0]["Action"] == ["logs:CreateLogStream", "logs:PutLogEvents"]
    assert "*" not in statements[0]["Resource"]
    for letter in ("A", "B"):
        function = template["Resources"]["Function"+letter]["Properties"]
        assert function["Timeout"] == 3 and function["MemorySize"] == 128
        assert "event[" not in function["Code"]["ZipFile"] and "print(" not in function["Code"]["ZipFile"]
        assert template["Resources"]["Logs"+letter]["Properties"]["RetentionInDays"] == 3


def test_stack_plan_digest_covers_changes_the_property_values_view_drops(native):
    from aigp_console_api.onboarding_contracts import content_digest

    resources = list(validation_template(native.settings["run"])["Resources"])

    class Executed(Exception):
        pass

    class Cfn:
        def validate_template(self, **request):
            return {}

        def create_change_set(self, **request):
            return {"Id": "owned:change-set", "StackId": "owned:stack"}

        def get_waiter(self, name):
            return SimpleNamespace(wait=lambda **request: None)

        def describe_change_set(self, **request):
            names = resources if not request.get("IncludePropertyValues") else resources[:4]
            return {"StackId": "owned:stack", "ExecutionStatus": "AVAILABLE",
                    "Changes": [{"ResourceChange": {"LogicalResourceId": name, "Action": "Add"}} for name in names]}

        def describe_events(self, **request):
            return {"OperationEvents": []}

        def execute_change_set(self, **request):
            raise Executed

    native.cfn, native.identity = Cfn(), {"Arn": "arn:aws:sts::123456789012:assumed-role/owner/session"}
    with pytest.raises(Executed):
        native.provision_stack()
    plan = private_read(native.directory/"stack-plan.json")
    assert [row["ResourceChange"]["LogicalResourceId"] for row in plan["changes"]] == resources
    assert plan["effects_sha256"] == content_digest(plan["changes"])


def test_configuration_has_exact_composite_policies_and_no_application_specific_business_schema(native):
    configuration = validate_configuration(private_read(native.directory/"onboarding-configuration.json"))
    assert len(configuration.profiles) == 2 and len(configuration.lambda_runtime_bindings) == 2
    assert {profile.allocation_policy.scope_ref for profile in configuration.profiles} == {
        coordinates(letter)["scope_ref"] for letter in ("a", "b")}
    assert all(profile.allocation_policy.environment == ENVIRONMENT for profile in configuration.profiles)
    assert all(profile.allocation_policy.organisation_ref == ORGANISATION for profile in configuration.profiles)
    assert all(set(profile) == {"allocation_policy", "source_revision", "sdk_release_ref", "services"}
               for profile in configuration.model_dump(mode="json")["profiles"])
    assert all("*" not in scope for profile in configuration.profiles
               for scope in (profile.allocation_policy.scope_ref, profile.allocation_policy.application_ref))


@shaped("s3")
class PrivateS3:
    def __init__(self, *, tamper=False):
        self.put = None
        self.stream = None
        self.tamper = tamper

    def get_bucket_versioning(self, **_):
        return {"Status": "Enabled"}

    def get_public_access_block(self, **_):
        return {"PublicAccessBlockConfiguration": {field: True for field in
            ("BlockPublicAcls", "BlockPublicPolicy", "IgnorePublicAcls", "RestrictPublicBuckets")}}

    def get_bucket_encryption(self, **_):
        return {"ServerSideEncryptionConfiguration": {"Rules": [{"ApplyServerSideEncryptionByDefault": {
            "SSEAlgorithm": "AES256"}}]}}

    def put_object(self, **arguments):
        self.put = arguments
        return {"VersionId": "immutable-version"}

    def get_object(self, **arguments):
        assert arguments["VersionId"] == "immutable-version"
        self.stream = io.BytesIO(self.put["Body"]+(b" " if self.tamper else b""))
        return {"VersionId": "immutable-version", "Body": self.stream}


def test_native_configuration_upload_is_create_only_exact_version_account_digest_and_closes_body(native):
    native.s3 = PrivateS3()
    refs = native.upload_configuration("b"*40)
    assert native.s3.put["IfNoneMatch"] == "*"
    assert native.s3.put["ExpectedBucketOwner"] == native.settings["account"]
    assert native.s3.put["ServerSideEncryption"] == "AES256"
    assert refs["OnboardingConfigurationVersion"] == "immutable-version"
    assert refs["OnboardingConfigurationKey"] == f"approved-platform/onboarding/{refs['OnboardingConfigurationSha256']}.json"
    assert native.s3.stream.closed
    approved = private_read(native.directory/"onboarding-configuration.json")
    assert all(profile["source_revision"] == "b"*40 for profile in approved["profiles"])
    assert len(refs["RuntimeObservationLambdaArns"].split(",")) == 4


def test_native_configuration_upload_fails_closed_after_version_readback_tampering(native):
    native.s3 = PrivateS3(tamper=True)
    with pytest.raises(ValueError, match="exact version"):
        native.upload_configuration("b"*40)
    assert native.s3.stream.closed
    assert "configuration" not in native.resources


@shaped("cognito-idp")
class OwnedCognito:
    class UserNotFoundException(Exception):
        pass

    class ResourceNotFoundException(Exception):
        pass

    exceptions = SimpleNamespace(UserNotFoundException=UserNotFoundException,
                                 ResourceNotFoundException=ResourceNotFoundException)

    def __init__(self, user, group, *, subject="owned-sub", consumer=False):
        self.user, self.group, self.subject, self.consumer = user, group, subject, consumer
        self.deleted_users, self.deleted_groups = [], []

    def admin_get_user(self, **arguments):
        return {"Username": arguments["Username"], "UserAttributes": [
            {"Name": "sub", "Value": self.subject}, {"Name": "name", "Value": self.user["marker"]}]}

    def admin_delete_user(self, **arguments):
        self.deleted_users.append(arguments["Username"])

    def get_group(self, **_):
        return {"Group": {"Description": self.group["description"]}}

    def list_users_in_group(self, **_):
        return {"Users": [{"Username": "foreign-consumer"}] if self.consumer else []}

    def delete_group(self, **arguments):
        self.deleted_groups.append(arguments["GroupName"])


def owned_identities(native, **changes):
    marker = f"{MARKER}:{native.settings['run']}:a"
    user = {"username": "owned-user", "subject": "owned-sub", "marker": marker, "role": "a", "group": "owned-group"}
    group = {"name": "owned-group", "description": marker}
    native.resources.update(users=[user], groups=[group])
    native.cognito = OwnedCognito(user, group, **changes)
    return native.cognito


def test_cleanup_requires_immutable_identity_ownership_before_any_deletion(native):
    client = owned_identities(native, subject="foreign-sub")
    with pytest.raises(ValueError, match="ownership changed"):
        native.cleanup_identities()
    assert client.deleted_users == client.deleted_groups == []


def test_cleanup_preserves_a_group_that_acquired_another_consumer(native):
    client = owned_identities(native, consumer=True)
    with pytest.raises(ValueError, match="foreign identity"):
        native.cleanup_identities()
    assert client.deleted_users == ["owned-user"] and client.deleted_groups == []


def test_cleanup_removes_only_owned_test_identities_and_secret_files(native):
    client = owned_identities(native)
    private_write(native.directory/"identities.json", {"a": {"password": "private-password"}})
    private_write(native.directory/"tokens.json", {"a": "private-access-token"})
    assert native.cleanup_identities() == ["a"]
    assert client.deleted_users == ["owned-user"] and client.deleted_groups == ["owned-group"]
    assert not (native.directory/"identities.json").exists() and not (native.directory/"tokens.json").exists()
    assert private_read(native.directory/"identity-cleanup.json")["existing_users_modified"] is False


def test_private_artifact_reads_reject_permissive_or_symlinked_credentials(native):
    path = native.directory/"unsafe.json"
    path.write_text('{"password":"secret"}')
    path.chmod(0o644)
    with pytest.raises(ValueError, match="private"):
        private_read(path)
    linked = native.directory/"linked.json"
    linked.symlink_to(native.directory/"settings.json")
    with pytest.raises(ValueError, match="regular"):
        private_read(linked)


def test_http_errors_and_exchange_evidence_never_reflect_authentication_or_response_secrets():
    client = httpx.Client(base_url="https://console.example", transport=httpx.MockTransport(
        lambda request: httpx.Response(403, json={"password": "secret-password", "token": "secret-access-token"})))
    validator = HostedAcceptance({"url": "https://console.example"}, {"a": "secret-access-token"}, client=client)
    with pytest.raises(ValueError) as error:
        validator.request("a", "/v1/operations/insights")
    assert "secret-password" not in str(error.value) and "secret-access-token" not in str(error.value)
    assert "secret" not in json.dumps(validator.exchanges)


def test_actual_two_application_http_journey_registers_verifies_and_denies_cross_workspace_reads(native, monkeypatch):
    configuration = validate_configuration(private_read(native.directory/"onboarding-configuration.json"))
    users = {}
    for role in ("admin", "approver", "a", "b"):
        administrator = role in {"admin", "approver"}
        scopes = {ORGANISATION, *(coordinates(letter)["scope_ref"] for letter in ("a", "b"))} if administrator else {
            coordinates(role)["scope_ref"]}
        users[role] = ConsolePrincipal(identity=PrincipalIdentity(principal_type=PrincipalType.HUMAN,
            subject_key=role, identity_provider="local", security_domain_id=DOMAIN),
            actions=frozenset(ADMIN_ACTIONS if administrator else READ_ACTIONS), scope_refs=frozenset(scopes))
    service = OnboardingService(MemoryOnboardingRepository(),
        policies=tuple(profile.allocation_policy for profile in configuration.profiles))
    PlatformRegistrationComposition(service, configuration, principal_resolver=lambda identity: users[identity.subject_key])
    service.dispatcher = lambda scope, operation: OnboardingExecutor(service).run(scope, operation)

    class Infrastructure:
        bindings = {binding.binding_ref: binding for binding in configuration.lambda_runtime_bindings}

        def observe(self, **query):
            binding = self.bindings[query["binding_ref"]]
            now = utc_now()
            return RuntimeInfrastructureEvidence(**query, provider="controlled:qualified-native-read",
                observed_at=now, expires_at=now+timedelta(minutes=5), infrastructure_status="ready",
                configured_version="1", expected_configuration_digest=binding.configuration_digest,
                observation_digest="sha256:"+"2"*64, source="controlled:runtime",
                reason_code="controlled-infrastructure-only")

    service.runtime_observation_provider = Infrastructure()
    monkeypatch.setenv("AIGP_CONSOLE_AUTH_MODE", "api_gateway")
    monkeypatch.delenv("AIGP_CONSOLE_ASSISTANT_MODEL_ID", raising=False)
    monkeypatch.setattr(service_module, "service_from_environment", lambda _: service)
    from aigp_console_api.main import create_app
    client = TestClient(create_app(ConsoleState()))

    def caller(request: Request):
        role = request.headers.get("authorization", "").removeprefix("Bearer ").removesuffix("-token")
        if role not in users:
            raise HTTPException(401, "Verified controlled user required")
        return users[role]

    client.app.dependency_overrides[resolve_principal] = caller
    validator = HostedAcceptance(native.settings, {role: role+"-token" for role in users}, client=client)
    evidence = validator.validate(configuration.model_dump(mode="json"), sleep=lambda _: None)
    assert len(evidence["applications"]) == 2
    assert all(row["effects_verified"] == row["service_entries"] == 8 for row in evidence["applications"])
    assert all(row["admission"] == "quarantined" and row["ordinary_traffic_verified"] is False
               for row in evidence["applications"])
    assert evidence["cross_application_denial_roles"] == ["a", "b"]
    assert len([exchange for exchange in evidence["exchanges"] if exchange["status"] in {403, 404}]) == 14
    assert "private-native-owner" not in json.dumps(evidence)
