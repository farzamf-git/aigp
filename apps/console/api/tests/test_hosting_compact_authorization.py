"""Compact authorization preserves deployed grants and fits native Lambda bounds."""
import hashlib
import importlib.util
import io
import json
from pathlib import Path

import pytest
from botocore.exceptions import ClientError

from apps.console.api.tests.aws_shapes import shaped
from aigp_console_api.authorization_configuration import load_authorization_artifact

ROOT = Path(__file__).resolve().parents[4]
spec = importlib.util.spec_from_file_location("compact_authorization_host", ROOT / "apps/console/infra/tools/host.py")
hosting = importlib.util.module_from_spec(spec)
spec.loader.exec_module(hosting)


def expanded_mappings():
    # The expanded deployment posture, including the separate scoped operator.
    common = ["onboarding:read", "contracts:read", "configuration:read",
              "temporal:read", "temporal:execution:read", "temporal:metrics:read"]
    admin = ["governance:read", "governance:manage", "retention:manage", "control:read", "control:draft",
             "control:simulate", "control:activate", "fleet:read", "releases:read", "evidence:query",
             "build:read", "execute:read", *common]
    operator = ["execute:read", "execute:prepare", "execute:approve", "execute:promote", "fleet:read",
                "releases:read", "evidence:query", "execute:retire", "hitl:decide", *common,
                "onboarding:plan", "onboarding:retire-plan", "onboarding:approve", "onboarding:apply", "onboarding:reconcile"]
    monitor = ["fleet:read", "releases:read", "evidence:query", "onboarding:read",
               "temporal:read", "temporal:execution:read", "temporal:metrics:read"]
    roles = {
        "Admin": admin, "aigp-console-admin": admin,
        "aigp-console-builder": ["governance:read", "build:read", "build:edit", "build:test", "build:submit-ci",
                                 "build:nominate", "releases:read", "evidence:query", *common, "onboarding:draft",
                                 "onboarding:validate", "onboarding:plan", "contracts:draft",
                                 "configuration:draft", "configuration:compile", "temporal:routing:plan"],
        "aigp-console-observer": monitor, "aigp-console-viewer": monitor,
        "aigp-console-operator": operator, "aigp-console-sandbox-operator": operator,
    }
    scopes = {role: ["application:reference", "environment:reference"] for role in roles}
    scopes["aigp-console-sandbox-operator"] = ["application:sandbox"]
    return roles, scopes


@shaped("s3")
class PrivateS3:
    def __init__(self):
        self.objects, self.requests = {}, []

    def put_object(self, **request):
        self.requests.append(("put", request.copy()))
        key = (request["Bucket"], request["Key"])
        assert request["IfNoneMatch"] == "*"
        if key in self.objects:
            raise ClientError({"Error": {"Code": "PreconditionFailed", "Message": "exists"}}, "PutObject")
        version = f"immutable-version-{len(self.objects) + 1}"
        self.objects[key] = (version, bytes(request["Body"]))
        return {"VersionId": version}

    def get_object(self, **request):
        self.requests.append(("get", request.copy()))
        version, content = self.objects[(request["Bucket"], request["Key"])]
        assert request.get("VersionId", version) == version
        return {"VersionId": version, "ContentLength": len(content), "Body": io.BytesIO(content)}

    def head_object(self, **request):
        version, _ = self.objects[(request["Bucket"], request["Key"])]
        return {"VersionId": version}


@pytest.fixture
def configured(tmp_path, monkeypatch):
    # Hermetic: template defaults (production) unless a test writes its own hardening file.
    monkeypatch.setattr(hosting, "HARDENING_FILE", tmp_path / "hardening.toml")
    host = object.__new__(hosting.Hosting)
    host.stack, host.bundle, host.account, host.region = "aigp-console-shared", tmp_path, "123456789012", "us-west-2"
    host.s3 = PrivateS3()
    (tmp_path / "console-lambda.zip").write_bytes(b"controlled-lambda")
    roles, scopes = expanded_mappings()
    current = {
        "UseExternalIdentity": "true", "JwtIssuer": "https://shared-issuer.example/pool", "JwtAudience": "shared-client",
        "IdentityProviderKind": "cognito", "ExternalUserPoolId": "us-west-2_shared", "ExternalIdentityRegion": "us-west-2",
        "IssuerTenantId": "shared-tenant", "ProviderTenantMappingsJson": '{"cognito:shared-tenant":"security-domain:shared"}',
        "RoleActionMappingsJson": json.dumps(roles, separators=(",", ":")),
        "GroupScopeMappingsJson": json.dumps(scopes, separators=(",", ":")),
    }
    state = {
        "Parameters": [{"ParameterKey": key, "ParameterValue": value} for key, value in current.items()],
        "Outputs": [{"OutputKey": "ConsoleManifestBucketName", "OutputValue": "private-console-manifests"},
                    {"OutputKey": "ConsoleStateTableName", "OutputValue": "console-state"},
                    {"OutputKey": "ConsoleEventBusName", "OutputValue": "console-events"}],
    }
    host.stack_state = lambda name: ({"Outputs": [{"OutputKey": "ArtifactBucket", "OutputValue": "private-artifacts"}]}
                                    if name.endswith("-artifacts") else state)
    host.check_bundle = lambda: {"lambda_sha256": hashlib.sha256(b"controlled-lambda").hexdigest(), "source_revision": "a" * 40}
    captured = {}
    host.create_plan = lambda template, name, parameters: captured.update(template=template, parameters=parameters) or {
        "effects": [], "parameters": list(parameters),
    }
    return host, state, current, captured


def test_plan_uploads_exact_private_versioned_grants_and_preserves_identity(configured):
    host, _, current, captured = configured
    host.plan("https://console.example")
    receipt = json.loads((host.bundle / "hosting-receipt.json").read_text())
    artifact = receipt["authorization_artifact"]
    assert artifact["bucket"] == "private-console-manifests"
    assert artifact["key"] == f"authorization-config/{artifact['sha256']}.json"
    assert artifact["version"].startswith("immutable-version-")
    loaded = load_authorization_artifact(host.s3, artifact["bucket"], artifact["key"], artifact["version"],
                                         artifact["sha256"], trusted_bucket="private-console-manifests")
    assert loaded["role_actions"] == json.loads(current["RoleActionMappingsJson"])
    assert loaded["group_scopes"] == json.loads(current["GroupScopeMappingsJson"])
    assert "execute:approve" not in loaded["role_actions"]["aigp-console-builder"]
    assert "control:activate" not in loaded["role_actions"]["aigp-console-operator"]
    assert not any(action.endswith((":apply", ":approve", ":draft")) for action in loaded["role_actions"]["aigp-console-viewer"])
    assert loaded["group_scopes"]["aigp-console-sandbox-operator"] == ["application:sandbox"]
    parameters = {item["ParameterKey"]: item for item in captured["parameters"]}
    for name in ("JwtIssuer", "JwtAudience", "IssuerTenantId", "ExternalUserPoolId", "ProviderTenantMappingsJson"):
        assert parameters[name]["UsePreviousValue"] is True
    assert parameters["RoleActionMappingsJson"]["ParameterValue"] == "{}"
    assert parameters["GroupScopeMappingsJson"]["ParameterValue"] == "{}"
    for name, field in zip(hosting.AUTHORIZATION_PARAMETERS, ("bucket", "key", "version", "sha256"), strict=True):
        assert parameters[name]["ParameterValue"] == artifact[field]
    assert all(value["environment_json_bytes"] <= 4096 and value["update_configuration_bytes"] < 5120
               for value in receipt["lambda_configuration_sizes"].values())


def test_plan_applies_and_preserves_exact_application_layer(configured):
    host, state, _, captured = configured
    layer = "arn:aws:lambda:us-west-2:123456789012:layer:approved-consumer:7"
    path = host.bundle / "approved-layer.json"
    path.write_text(json.dumps({"AdoptionLayerArn": layer}))
    host.plan("https://console.example", platform_config=path)
    parameters = {item["ParameterKey"]: item for item in captured["parameters"]}
    assert parameters["AdoptionLayerArn"]["ParameterValue"] == layer
    state["Parameters"].append({"ParameterKey": "AdoptionLayerArn", "ParameterValue": layer})
    host.plan("https://console.example")
    parameters = {item["ParameterKey"]: item for item in captured["parameters"]}
    assert parameters["AdoptionLayerArn"] == {
        "ParameterKey": "AdoptionLayerArn", "UsePreviousValue": True,
    }
    for function in ("ConsoleApiFunction", "ConsoleWorkerFunction"):
        assert captured["template"]["Resources"][function]["Properties"]["Layers"]["Fn::If"][1] == [
            {"Ref": "AdoptionLayerArn"},
        ]


@pytest.mark.parametrize("layer", [
    "arn:aws:lambda:us-west-2:999999999999:layer:foreign-consumer:7",
    "arn:aws:lambda:us-east-1:123456789012:layer:foreign-consumer:7",
    "arn:aws:lambda:us-west-2:123456789012:layer:mutable-consumer",
])
def test_foreign_or_unversioned_application_layer_fails_before_publication(configured, layer):
    host, _, _, captured = configured
    path = host.bundle / "invalid-layer.json"
    path.write_text(json.dumps({"AdoptionLayerArn": layer}))
    with pytest.raises(ValueError, match="immutable version"):
        host.plan("https://console.example", platform_config=path)
    assert captured == {}
    assert host.s3.requests == []


def test_longest_exact_compact_refs_fit_and_expanded_inline_maps_are_rejected(configured):
    host, state, _, _ = configured
    template = hosting.load_planned_template()  # as host.py plans it: token-catalog scopes filled (iam_render)
    values = hosting.effective_parameter_values(template, state, [])
    resources = host.configuration_resource_bindings(state)
    with pytest.raises(ValueError, match="configuration request size"):
        hosting.lambda_configuration_sizes(template, values, resources, account=host.account, region=host.region, stack=host.stack)
    values.update(AuthorizationArtifactBucket="b" * 63,
                  AuthorizationArtifactKey="authorization-config/" + "a" * 64 + ".json",
                  AuthorizationArtifactVersion="v" * 1024, AuthorizationArtifactSha256="a" * 64,
                  RoleActionMappingsJson="{}", GroupScopeMappingsJson="{}")
    sizes = hosting.lambda_configuration_sizes(template, values, resources, account=host.account, region=host.region, stack=host.stack)
    assert sizes["ConsoleApiFunction"]["environment_json_bytes"] <= 4096
    assert sizes["ConsoleApiFunction"]["update_configuration_bytes"] < 5120
    assert sizes["ConsoleWorkerFunction"]["environment_json_bytes"] <= 4096


def test_compact_native_ports_fit_alongside_full_authorization_reference_preflight(configured):
    host, state, _, _ = configured
    template = hosting.load_planned_template()  # as host.py plans it: token-catalog scopes filled (iam_render)
    values = hosting.effective_parameter_values(template, state, [])
    resources = host.configuration_resource_bindings(state)
    values.update(AuthorizationArtifactBucket="b" * 63,
                  AuthorizationArtifactKey="authorization-config/" + "a" * 64 + ".json",
                  AuthorizationArtifactVersion="v" * 1024, AuthorizationArtifactSha256="a" * 64,
                  RoleActionMappingsJson="{}", GroupScopeMappingsJson="{}")
    for capability in ("Onboarding", "Temporal"):
        values.update({
            capability + "Factory": f"aigp_console_api.providers.aws.platform_{capability.lower()}:configure",
            capability + "ConfigurationBucket": "b" * 63,
            capability + "ConfigurationKey": f"approved-platform/{capability.lower()}/" + "a" * 64 + ".json",
            capability + "ConfigurationVersion": "v" * 32,
            capability + "ConfigurationSha256": "a" * 64,
        })
    sizes = hosting.lambda_configuration_sizes(template, values, resources,
        account=host.account, region=host.region, stack=host.stack)
    assert all(row["environment_json_bytes"] <= 4096 and row["update_configuration_bytes"] < 5120
               for row in sizes.values())


def test_partial_map_update_reads_prior_exact_version_and_keeps_other_grants(configured):
    host, state, current, _ = configured
    host.plan("https://console.example")
    first = json.loads((host.bundle / "hosting-receipt.json").read_text())
    for item in first["parameters"]:
        if "ParameterValue" in item:
            previous = next((entry for entry in state["Parameters"] if entry["ParameterKey"] == item["ParameterKey"]), None)
            if previous is not None:
                previous["ParameterValue"] = item["ParameterValue"]
            else:
                state["Parameters"].append(item.copy())
    path = host.bundle / "partial-identity.json"
    roles = json.loads(current["RoleActionMappingsJson"])
    roles["aigp-console-builder"] = [item for item in roles["aigp-console-builder"] if item != "build:edit"]
    path.write_text(json.dumps({"RoleActionMappingsJson": json.dumps(roles)}))
    host.plan("https://console.example", identity_config=path)
    second = json.loads((host.bundle / "hosting-receipt.json").read_text())
    artifact = second["authorization_artifact"]
    loaded = load_authorization_artifact(host.s3, artifact["bucket"], artifact["key"], artifact["version"],
                                         artifact["sha256"], trusted_bucket="private-console-manifests")
    assert loaded["role_actions"] == roles
    assert loaded["group_scopes"] == json.loads(current["GroupScopeMappingsJson"])
    assert any(kind == "get" and request.get("VersionId") == first["authorization_artifact"]["version"]
               for kind, request in host.s3.requests)


def test_repeated_plan_reuses_reviewed_exact_version_without_new_grants_write(configured):
    host, state, _, _ = configured
    host.plan("https://console.example")
    first = json.loads((host.bundle / "hosting-receipt.json").read_text())
    for item in first["parameters"]:
        if "ParameterValue" in item:
            previous = next((entry for entry in state["Parameters"] if entry["ParameterKey"] == item["ParameterKey"]), None)
            if previous is not None:
                previous["ParameterValue"] = item["ParameterValue"]
            else:
                state["Parameters"].append(item.copy())
    before = sum(kind == "put" and request["Key"].startswith("authorization-config/") for kind, request in host.s3.requests)
    host.plan("https://console.example")
    second = json.loads((host.bundle / "hosting-receipt.json").read_text())
    assert second["authorization_artifact"] == first["authorization_artifact"]
    assert sum(kind == "put" and request["Key"].startswith("authorization-config/") for kind, request in host.s3.requests) == before


def test_compact_loader_uses_existing_private_manifest_access_and_never_public_web(configured):
    host, _, _, captured = configured
    host.plan("https://console.example")
    template = captured["template"]
    bucket = template["Resources"]["ConsoleManifestBucket"]["Properties"]
    assert all(bucket["PublicAccessBlockConfiguration"].values())
    assert bucket["VersioningConfiguration"]["Status"] == "Enabled"
    statements = template["Resources"]["ConsoleStateDeliveryManagedPolicy"]["Properties"]["PolicyDocument"]["Statement"]
    manifests = next(statement for statement in statements if statement.get("Sid") == "Manifests")
    assert manifests["Resource"] == {"Fn::Sub": "${ConsoleManifestBucket.Arn}/*"}
    assert "s3:GetObjectVersion" in manifests["Action"]
    artifact_puts = [request for kind, request in host.s3.requests if kind == "put" and request["Key"].startswith("authorization-config/")]
    assert len(artifact_puts) == 1
    assert artifact_puts[0]["Bucket"] == "private-console-manifests"
    variables = template["Resources"]["ConsoleApiFunction"]["Properties"]["Environment"]["Variables"]
    assert variables["AIGP_CONSOLE_GROUP_SCOPES"]["Fn::If"][:2] == ["HasAuthorizationArtifact", "{}"]
    assert variables["AIGP_CONSOLE_ROLE_ACTIONS"]["Fn::If"][:2] == ["HasAuthorizationArtifact", "{}"]


@pytest.mark.parametrize("compact", [True, False])
def test_oversized_native_configuration_is_rejected_before_any_s3_or_change_set_write(configured, compact):
    host, state, _, captured = configured
    next(item for item in state["Parameters"] if item["ParameterKey"] == "IssuerTenantId")["ParameterValue"] = "x" * 5000
    if not compact:
        state["Outputs"] = [item for item in state["Outputs"] if item["OutputKey"] != "ConsoleManifestBucketName"]
    with pytest.raises(ValueError, match="configuration request size"):
        host.plan("https://console.example")
    assert not any(kind == "put" for kind, _ in host.s3.requests)
    assert captured == {}
    assert not (host.bundle / "authorization-config.json").exists()
    assert not (host.bundle / "hosting-receipt.json").exists()


def test_builtin_empty_unconfigured_groups_preserve_signed_claim_legacy_posture(configured):
    host, state, _, _ = configured
    for item in state["Parameters"]:
        if item["ParameterKey"] == "UseExternalIdentity":
            item["ParameterValue"] = "false"
        elif item["ParameterKey"] == "GroupScopeMappingsJson":
            item["ParameterValue"] = "{}"
    state["Parameters"] = [item for item in state["Parameters"] if item["ParameterKey"] != "IssuerTenantId"]
    host.plan("https://console.example")
    receipt = json.loads((host.bundle / "hosting-receipt.json").read_text())
    assert "authorization_artifact" not in receipt
    assert not any(kind == "put" and request["Key"].startswith("authorization-config/") for kind, request in host.s3.requests)


def test_explicit_builtin_compact_empty_groups_remain_approved_deny_all(configured):
    host, state, _, _ = configured
    roles, _ = expanded_mappings()
    content = hosting.canonical({"schema_version": "aigp.console.authorization.v1", "role_actions": roles, "group_scopes": {}})
    digest = hashlib.sha256(content).hexdigest()
    bucket, key = "private-console-manifests", f"authorization-config/{digest}.json"
    result = host.s3.put_object(Bucket=bucket, Key=key, Body=content, IfNoneMatch="*")
    for item in state["Parameters"]:
        if item["ParameterKey"] == "UseExternalIdentity":
            item["ParameterValue"] = "false"
        elif item["ParameterKey"] == "GroupScopeMappingsJson":
            item["ParameterValue"] = "{}"
    state["Parameters"].extend({"ParameterKey": name, "ParameterValue": value}
                               for name, value in zip(hosting.AUTHORIZATION_PARAMETERS, (bucket, key, result["VersionId"], digest), strict=True))
    host.plan("https://console.example")
    artifact = json.loads((host.bundle / "hosting-receipt.json").read_text())["authorization_artifact"]
    assert artifact["version"] == result["VersionId"]
    assert load_authorization_artifact(host.s3, bucket, key, artifact["version"], digest, trusted_bucket=bucket)["group_scopes"] == {}


def test_cf_outputs_expose_only_bounded_exact_authorization_refs(configured):
    host, _, _, captured = configured
    host.plan("https://console.example")
    template = captured["template"]
    for parameter in hosting.AUTHORIZATION_PARAMETERS:
        output = template["Outputs"]["Console" + parameter]
        assert output["Condition"] == "HasAuthorizationArtifact"
        assert output["Value"] == {"Ref": parameter}


def test_owned_identity_migration_preserves_explicit_role_and_scope_grants(configured):
    host, _state, _current, captured = configured
    identity = host.bundle / "owned-identity.json"
    roles = {"console-admin": ["control:read", "marketplace:read"],
             "console-builder": ["build:read", "marketplace:generate"]}
    scopes = {role: ["application:reference", "environment:reference"] for role in roles}
    identity.write_text(json.dumps({
        "CreateCognito": "true", "UseExternalIdentity": "false",
        "RoleActionMappingsJson": json.dumps(roles),
        "GroupScopeMappingsJson": json.dumps(scopes),
        "IssuerTenantId": "",
    }))
    host.plan("https://console.example", identity_config=identity)
    artifact = json.loads((host.bundle / "hosting-receipt.json").read_text())["authorization_artifact"]
    loaded = load_authorization_artifact(
        host.s3, artifact["bucket"], artifact["key"], artifact["version"],
        artifact["sha256"], trusted_bucket="private-console-manifests",
    )
    assert loaded["role_actions"] == roles
    assert loaded["group_scopes"] == scopes
    parameters = {item["ParameterKey"]: item for item in captured["parameters"]}
    assert parameters["UseExternalIdentity"]["ParameterValue"] == "false"
    assert "execute:approve" not in loaded["role_actions"]["console-builder"]


def test_owned_identity_cannot_disable_its_pool(configured):
    host, _state, _current, captured = configured
    identity = host.bundle / "invalid-owned-identity.json"
    identity.write_text(json.dumps({"CreateCognito": "false", "UseExternalIdentity": "false"}))
    with pytest.raises(ValueError, match="Cognito pool"):
        host.plan("https://console.example", identity_config=identity)
    assert captured == {}
    assert not host.s3.requests


DEMO_HARDENING = """mode = "demo"
[profiles.demo.console]
AIGP_CONSOLE_ONBOARDING_FACTORY = "aigp_console_api.onboarding.demo:install"
AIGP_CONSOLE_APPROVAL_ISSUER = "aigp_console_api.demo_mode:approval_issuer_factory"
[profiles.demo.infra]
DataDeletionPolicy = "Delete"
PointInTimeRecovery = "false"
BucketVersioning = "Suspended"
LogRetentionDays = "7"
HardeningMode = "demo"
"""


def test_plan_passes_the_selected_hardening_profile_but_not_the_onboarding_hook(configured):
    host, _, _, captured = configured
    (host.bundle / "hardening.toml").write_text(DEMO_HARDENING)
    host.plan("https://console.example")
    parameters = {item["ParameterKey"]: item.get("ParameterValue") for item in captured["parameters"]}
    assert {name: parameters[name] for name in (
        "DataDeletionPolicy", "PointInTimeRecovery", "BucketVersioning", "LogRetentionDays", "HardeningMode",
        "ApprovalIssuer",
    )} == {
        "DataDeletionPolicy": "Delete", "PointInTimeRecovery": "false", "BucketVersioning": "Suspended",
        "LogRetentionDays": "7", "HardeningMode": "demo",
        "ApprovalIssuer": "aigp_console_api.demo_mode:approval_issuer_factory",
    }
    assert "OnboardingFactory" not in parameters
    path = host.bundle / "platform.json"
    path.write_text(json.dumps({"OnboardingFactory": "approved.adopter:factory"}))
    host.plan("https://console.example", platform_config=path)
    keys = [item["ParameterKey"] for item in captured["parameters"]]
    assert len(keys) == len(set(keys))
    parameters = {item["ParameterKey"]: item.get("ParameterValue") for item in captured["parameters"]}
    assert parameters["OnboardingFactory"] == "approved.adopter:factory"
    assert parameters["HardeningMode"] == "demo"


def test_environment_data_maps_the_onboarding_factory_and_a_file_cannot_override_it(configured):
    host, _, _, captured = configured
    host.plan("https://console.example", platform_values={"OnboardingFactory": "approved.adopter:factory"})
    parameters = {item["ParameterKey"]: item.get("ParameterValue") for item in captured["parameters"]}
    assert parameters["OnboardingFactory"] == "approved.adopter:factory"
    path = host.bundle / "platform.json"
    path.write_text(json.dumps({"OnboardingFactory": "other.adopter:factory"}))
    with pytest.raises(ValueError, match="environment data"):
        host.plan("https://console.example", platform_config=path,
                  platform_values={"OnboardingFactory": "approved.adopter:factory"})


def test_a_hosted_stack_refuses_the_demo_onboarding_factory(configured):
    host, _, _, _ = configured
    with pytest.raises(ValueError, match="DEMO_SIGNING_KEY"):
        host.plan("https://console.example", platform_values={"OnboardingFactory": hosting.DEMO_ONBOARDING_FACTORY})
