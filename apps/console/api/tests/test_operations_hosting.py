"""Check assistant permissions and hosting updates without issuing AWS calls."""
import importlib.util
from pathlib import Path

ROOT = Path(__file__).resolve().parents[4]
spec = importlib.util.spec_from_file_location("operations_hosting", ROOT / "apps/console/infra/tools/host.py")
hosting = importlib.util.module_from_spec(spec)
spec.loader.exec_module(hosting)


def test_assistant_model_has_one_owner_the_agent_model_profiles():

    template = hosting.load_planned_template()  # the Console API role's policies rendered from the catalog (T3.1)
    statements = template["Resources"]["ConsoleApiRole"]["Properties"]["Policies"][0]["PolicyDocument"]["Statement"]
    # The Assistant route calls the model_profiles.toml models, granted by AigpAgentsReadOnlyPolicy; no second path.
    assert "AssistantModelId" not in template["Parameters"] and "HasAssistantModel" not in template["Conditions"]
    assert "AIGP_CONSOLE_ASSISTANT_MODEL_ID" not in template["Resources"]["ConsoleApiFunction"]["Properties"]["Environment"]["Variables"]
    assert template["Resources"]["AigpAgentsReadOnlyPolicy"]["Properties"]["Roles"] == [{"Ref": "ConsoleApiRole"}]
    allowed_writes = next(item for item in statements if item.get("Sid") == "AuthorizedCommandWrites")
    partitions = allowed_writes["Condition"]["ForAllValues:StringEquals"]["dynamodb:LeadingKeys"]
    assert {"build-setups", "hitl-decisions"} <= set(partitions)
    assert not {"evidence", "worker-documents", "candidates"} & set(partitions)


def test_api_and_worker_load_the_same_optional_adoption_registry_and_layer():
    import yaml

    template = yaml.load((ROOT / "apps/console/infra/templates/console.yaml").read_text(), Loader=hosting.CfnLoader)
    api = template["Resources"]["ConsoleApiFunction"]["Properties"]
    worker = template["Resources"]["ConsoleWorkerFunction"]["Properties"]
    factory = {"Fn::If": ["HasAdoptionFactory", {"Ref": "AdoptionFactory"}, {"Ref": "AWS::NoValue"}]}
    layer = {"Fn::If": ["HasAdoptionLayer", [{"Ref": "AdoptionLayerArn"}], {"Ref": "AWS::NoValue"}]}
    for function in (api, worker):
        assert function["Environment"]["Variables"]["AIGP_CONSOLE_ADOPTION_FACTORY"] == factory
        assert function["Layers"] == layer
        assert function["Environment"]["Variables"]["AIGP_CONSOLE_SECURITY_DOMAIN"] == {"Ref": "SecurityDomain"}
    for name in ("AIGP_CONSOLE_ACCOUNT_ID", "AIGP_CONSOLE_SOURCE_REVISION"):
        assert api["Environment"]["Variables"][name] == worker["Environment"]["Variables"][name]
    statements = template["Resources"]["ConsoleWorkerRole"]["Properties"]["Policies"][0]["PolicyDocument"]["Statement"]
    partition_writes = next(item for item in statements if "Condition" in item and "dynamodb:PutItem" in item["Action"])
    partitions = partition_writes["Condition"]["ForAllValues:StringEquals"]["dynamodb:LeadingKeys"]
    assert not {"scopes", "systems", "build-setups", "control-profiles", "control-activations", "targets", "reviews"} & set(partitions)


def configured_host(tmp_path):
    host = object.__new__(hosting.Hosting)
    host.stack, host.bundle = "owned-console", tmp_path
    host.account, host.region = "123456789012", "us-west-2"
    host.check_bundle = lambda: {"lambda_sha256": "digest", "source_revision": "a" * 40}
    host.upload = lambda *args: "version"
    host.stack_state = lambda name: (
        {"Outputs": [{"OutputKey": "ArtifactBucket", "OutputValue": "owned-assets"}]}
        if name.endswith("-artifacts") else
        {"Parameters": [{"ParameterKey": "AssistantModelId", "ParameterValue": "amazon.nova-lite-v1:0"},
                        {"ParameterKey": "AssistantModelRegion", "ParameterValue": "us-west-2"},
                        {"ParameterKey": "JwtIssuer", "ParameterValue": "https://shared.example"}]}
    )
    recorded = {}
    host.create_plan = lambda template, name, parameters: recorded.update(parameters=parameters) or {"effects": [], "parameters": list(parameters)}
    return host, recorded


def test_hosting_update_retains_existing_assistant_and_identity_configuration(tmp_path):
    host, recorded = configured_host(tmp_path)
    host.plan("https://console.example")
    for name in ("AssistantModelRegion", "JwtIssuer"):
        assert {"ParameterKey": name, "UsePreviousValue": True} in recorded["parameters"]
    # The removed parameter is dropped from the live stack, not carried forward.
    assert not any(item["ParameterKey"] == "AssistantModelId" for item in recorded["parameters"])


def test_explicit_model_configuration_is_bound_to_the_hosting_receipt(tmp_path):
    host, recorded = configured_host(tmp_path)
    host.plan("https://console.example", assistant_region="us-west-2")
    assert {"ParameterKey": "AssistantModelRegion", "ParameterValue": "us-west-2"} in recorded["parameters"]
    receipt = __import__("json").loads((tmp_path / "hosting-receipt.json").read_text())
    assert receipt["parameters"] == recorded["parameters"]
