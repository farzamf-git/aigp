"""DR29 A: the kit tooling is use-case agnostic; np.toml [[use_cases]] is the one owner of every per-use-case value.

The probe record derives exactly the values np ran with before the list existed (the persona scopes, the Try-the-agent
target, the kit checkout and manifest, the inference-profile tag). A second, fake use case "sample2" onboards by data
only: a record appended to np.toml, and its kit, give its config, scopes, tool permits and hook-up request inputs
with no code edit. Hermetic: no AWS, no kit checkout next to this repository.
"""

from __future__ import annotations

import copy
import importlib.util
import json
import sys
import tomllib
from argparse import Namespace
from pathlib import Path
from types import SimpleNamespace

import pytest

from aigp_console_api.onboarding.hookup_lambda import stack_name
from aigp_console_api.policy_routes import client_tool_permits

ROOT = Path(__file__).resolve().parents[4]
TOOLS = ROOT / "apps/console/infra/tools"
NP_TOML = ROOT / "apps/console/infra/config/np.toml"
FIXTURE = ROOT / "tests/fixtures/kit-names"


def _tool(name):
    spec = importlib.util.spec_from_file_location(f"use_cases_test_{name}", TOOLS / f"{name}.py")
    module = importlib.util.module_from_spec(spec)
    sys.modules[spec.name] = module
    spec.loader.exec_module(module)
    return module


hosting, runner, owners, kit_tool = _tool("host"), _tool("live_runner"), _tool("value_owners"), _tool("use_case_kit")

# np.toml [[use_cases]] owns the kit commit pin; the test reads it there.
PROBE_COMMIT = next(item["kit"]["commit"] for item in tomllib.loads(NP_TOML.read_text(encoding="utf-8"))["use_cases"]
                    if item["id"] == "probe")
# The values np.toml held as literals before [[use_cases]] (commit b09c6c8e): the derived config must equal them.
BEFORE = {
    # T8.5b: the base persona map only; the use cases' scopes come from their registry records.
    "GroupScopeMappingsJson": '{"console-builder":["application:reference",'
    '"environment:reference"],"console-admin":["application:reference","environment:reference",'
    '"hub:np"],"console-operator":["application:reference","environment:reference"],'
    '"console-identity-admin":["application:reference","environment:reference"],'
    '"console-superuser":["application:reference","environment:reference","hub:np"]}',
    "kit": {"dir": "../onboarding-agent/kit", "commit": PROBE_COMMIT,
            "repository": "https://github.com/example-org/onboarding-agent.git"},
    "kit_manifest": "../onboarding-agent/kit/manifest.yaml",
}

SAMPLE2 = """
[[use_cases]]
id = "sample2"
use_case_ref = "use-case:sample2"
application_ref = "application:sample2"
display_name = "Sample 2"
try_agent_target = "kit:dev/RuntimeTarget.Name"
generator = "aigp-sample2-kit-v1"

[use_cases.kit]
repository = "https://github.com/example-org/sample2-agent.git"
commit = "{commit}"
path = "kit"
local_path = "{checkout}"

# KMS-4: every use case has exactly one key step (live_state.use_case_key_step); onboarding adds it as data too.
[stack_steps.np-use-case-key-sample2]
stack = "aigp-np-key-sample2"
template = "apps/console/infra/templates/use-case-key.yaml"
capability = "hookup"
parameters = {{UseCaseRef = "use-case:sample2", DevResourcePrefix = "sample2", TestResourcePrefix = "sample2test", ProdResourcePrefix = "sample2prod"}}
"""


def sample2_config(tmp_path, commit="1" * 40):
    """np.toml plus one appended [[use_cases]] record (data only) and its kit (a manifest, two templates)."""
    kit = tmp_path / "sample2-agent" / "kit"
    kit.mkdir(parents=True)
    (kit / "runtime-target.yaml").write_text((FIXTURE / "runtime-target.yaml").read_text())
    (kit / "search-docs.yaml").write_text(json.dumps({"Resources": {"SearchDocsTarget": {
        "Type": "AWS::BedrockAgentCore::GatewayTarget", "Properties": {
            "Name": {"Fn::Sub": "${ResourcePrefix}-search-docs"},
            "TargetConfiguration": {"Mcp": {"Lambda": {"ToolSchema": {"InlinePayload": [{"Name": "search_docs"}]}}}}}}}}))
    (kit / "manifest.yaml").write_text(json.dumps({
        "runtime_repository": "aigp-np-sample2-agent", "kit_id": "sample2", "kind": "use_case",
        "use_case_ref": "use-case:sample2", "agent_ref": "agent:sample2", "package_ref": "sample2",
        "package_digest": "sha256:" + "0" * 64, "control_bundle_ref": "hub:np@1", "approved_bundle_version": 1,
        "control_bundle_digest": "sha256:" + "0" * 64, "release_seq": 1, "stack_name": "aigp-np-sample2-dev",
        "templates": ["runtime-target.yaml", "search-docs.yaml"],
        "stages": [{"name": name, "region": "us-west-2", "parameters": {"ResourcePrefix": prefix}}
                   for name, prefix in (("dev", "sample2"), ("test", "sample2test"), ("prod", "sample2prod"))]}))
    path = tmp_path / "np.toml"
    path.write_text(NP_TOML.read_text(encoding="utf-8") + SAMPLE2.format(commit=commit, checkout=kit.parent))
    return hosting.environment_config("np", path)


def probe_config():
    """np as committed, with the probe kit pointed at the CI fixture (no checkout next to this repository)."""
    config = copy.deepcopy(hosting.environment_config("np"))
    config["kit"]["dir"] = "tests/fixtures/kit-names"  # config["kit"] is the probe record's kit (one object)
    return config


# --- probe: the derived np config equals what np ran with ------------------------------------------------------

def test_the_probe_record_derives_todays_np_values():
    config = hosting.environment_config("np")
    assert config["identity"]["GroupScopeMappingsJson"] == BEFORE["GroupScopeMappingsJson"]
    assert {key: config["kit"][key] for key in BEFORE["kit"]} == BEFORE["kit"]
    assert config["approved_configuration"]["kit_manifest"] == BEFORE["kit_manifest"]
    assert config["stack_steps"]["np-inference-profiles"]["parameters"] == {"UseCaseTag": "probe"}
    assert config["kit"] is config["use_cases"][0]["kit"]
    # The live runner, the tag policy and the acceptance tests read the same derived values.
    assert runner.load_config("np")["identity"]["GroupScopeMappingsJson"] == BEFORE["GroupScopeMappingsJson"]
    assert kit_tool.environment("np")["kit"]["dir"] == BEFORE["kit"]["dir"]


def test_the_probe_try_agent_target_comes_from_the_record():
    assert "TryAgentTargetsJson" not in probe_config()["platform"]  # T8.5b: the record holds the resolved target


def test_the_derived_operator_scope_is_the_approved_clients_and_every_pausing_group_gets_it():
    config = hosting.environment_config("np")
    approved = json.loads((ROOT / config["approved_configuration"]["data"]).read_text())
    roles = json.loads((ROOT / "apps/console/infra/config/roles.json").read_text())["role_actions"]
    record = hosting.use_cases().records(config)[0]
    assert record.environment_scope_ref(config["environment"]) == approved["client"]["scope_ref"]
    assert record.application_ref == approved["client"]["application_ref"]
    assert set(config["use_case_grants"]["environment"]) == {
        group for group, actions in roles.items() if "execute:resilience" in actions}


def test_np_toml_names_no_sibling_checkout_outside_the_use_case_records():
    text = NP_TOML.read_text(encoding="utf-8")
    assert "[kit]" not in text and "kit_manifest" not in text and "GroupScopeMappingsJson =" not in text
    assert "TryAgentTargetsJson =" not in text
    for tool in ("host.py", "live_runner.py", "value_owners.py", "use_case_kit.py"):
        assert '"onboarding-agent"' not in (TOOLS / tool).read_text(encoding="utf-8"), tool


def test_a_kit_checkout_is_the_records_local_path_or_the_managed_one():
    use_cases = hosting.use_cases()
    record = use_cases.records(hosting.environment_config("np"))[0]
    assert record.checkout() == "../onboarding-agent" and record.kit.label == "onboarding-agent"
    managed = record.model_copy(update={"kit": record.kit.model_copy(update={"local_path": None})})
    assert managed.checkout() == "build/kits/probe"


def test_a_broken_record_fails_closed(tmp_path):
    path = tmp_path / "np.toml"
    path.write_text(NP_TOML.read_text(encoding="utf-8") + SAMPLE2.format(commit="1" * 40, checkout="x").replace(
        'id = "sample2"', 'id = "probe"'))
    with pytest.raises(ValueError, match="id values repeat"):
        hosting.environment_config("np", path)
    path.write_text(NP_TOML.read_text(encoding="utf-8").replace('use_case = "probe"', 'use_case = "nobody"'))
    with pytest.raises(ValueError, match="'nobody' is not one"):
        hosting.environment_config("np", path)


# --- sample2: a second use case onboards by data only ----------------------------------------------------------

def test_sample2_config_generation_scopes_and_try_target_come_from_its_record(tmp_path):
    config = sample2_config(tmp_path)
    # T8.5b: no Console parameter names sample2; its scopes and try target live in its registry record.
    assert "sample2" not in config["identity"]["GroupScopeMappingsJson"] and "TryAgentTargetsJson" not in config["platform"]
    assert hosting.kit_value(config, "dev/RuntimeTarget.Name", "sample2") == "sample2-runtime"
    assert hosting.kit_value(config, "prod/RuntimeTarget.Name", "sample2") == "sample2prod-runtime"
    # The default kit (the np Console client's) is still probe's.
    assert config["approved_configuration"]["kit_manifest"] == BEFORE["kit_manifest"]


def test_sample2_kit_checkout_is_checked_and_scanned(tmp_path):
    config = sample2_config(tmp_path, commit="2" * 40)
    checkouts = hosting.use_cases().checkouts(config)
    assert checkouts["sample2-agent"] == tmp_path / "sample2-agent"
    check = runner.kit_check(config, run=lambda *_a, **_k: None)
    assert not check.ok and f"git clone https://github.com/example-org/sample2-agent.git {tmp_path / 'sample2-agent'}" \
        in check.detail
    assert owners.Location(path="sample2-agent:kit/manifest.yaml").repo == "sample2-agent"
    assert owners.Location(path="sample2-agent:kit/manifest.yaml").relative == "kit/manifest.yaml"
    assert owners.Location(path="live-state:stacks.x").repo == "live-state"


def test_sample2_permits_and_hookup_request_inputs_come_from_its_kit_and_record(tmp_path, monkeypatch):
    config = sample2_config(tmp_path)
    args = Namespace(kit_dir=None, use_case="sample2", environment="np")
    monkeypatch.setattr(kit_tool, "environment", lambda _name: config)  # np.toml with the appended record
    kit = kit_tool.kit_dir(args)
    assert kit == tmp_path / "sample2-agent" / "kit"
    manifest, repository = kit_tool.load_manifest(kit, config)
    assert repository == "aigp-np-sample2-agent" and manifest.use_case_ref == "use-case:sample2"
    assert kit_tool.use_case_record(config, manifest.use_case_ref)["generator"] == "aigp-sample2-kit-v1"
    assert stack_name(manifest.use_case_ref, "dev", 1).startswith("aigp-hookup-")
    # The agent's tool route, named from its own kit, gets its Gateway permit with no code edit.
    tool = kit_tool.search_tool(kit, manifest.stages[0].parameters["ResourcePrefix"])
    assert tool == "sample2-search-docs___search_docs"
    approved = {"shared_gateway": {"gateway_arn": "arn:aws:bedrock-agentcore:us-west-2:111122223333:gateway/gw-1", "clients": [{
        "tools": [{"name": tool, "route_kind": "tool"}],
        "agent_client": {"client_id": "sample2-agent-client", "tools": [tool]}}]}}
    permits, skipped = client_tool_permits(approved, ["sample2-search-docs"])
    assert len(permits) == 1 and not skipped and "sample2-agent-client" in permits[0].statement
    with pytest.raises(kit_tool.StepRefused, match="'use-case:nobody' is not one"):
        kit_tool.use_case_record(config, "use-case:nobody")


def test_the_gateway_rate_limit_is_rendered_per_use_case_and_a_record_without_a_value_gets_no_entry(tmp_path):
    config = sample2_config(tmp_path)
    final = hosting.load_step_template(config["stack_steps"]["np-gw-foundation-final"], "np")
    assert config["stack_steps"]["np-gw-foundation-final"]["use_case_rate_limits"] is True
    assert not any(body["Type"] == "AWS::BedrockAgentCore::GatewayRateLimit" for body in final["Resources"].values())
    asked = []
    rendered = hosting.use_case_rate_limit(config, final, lambda names: asked.append(names) or {"probe": "agentclient"})
    assert asked == [{"probe": "aigp-np-identity/AgentClientId"}]  # sample2 sets no value: its client is never read
    limit = rendered["Resources"]["UseCaseRateLimit"]
    assert limit["Condition"] == "GatewayFinal"
    # T10.7 phase 1: retained, so dropping it from the template hands the limit to the record step without a gap
    assert (limit["DeletionPolicy"], limit["UpdateReplacePolicy"]) == ("Retain", "Retain")
    assert limit["Properties"]["Entries"] == [{"Dimensions": {"$.context.jwt.client_id": "agentclient", "targetName": "*"},
                                               "Requests": [{"Rate": 600, "Period": "minute"}]}]
    # No record sets a value: no AIGP rate limit at all.
    for item in config["use_cases"]:
        item.pop("gateway_requests_per_minute", None), item.pop("gateway_client_from_ssm", None)
    assert hosting.use_case_rate_limit(config, final, lambda names: pytest.fail("no client read")) is final


def test_the_tool_rate_limit_is_the_use_cases_own_value_and_a_record_without_one_gets_no_policy(tmp_path, monkeypatch):
    from aigp_console_api.policy_routes import tool_rate_limit_policy

    config = sample2_config(tmp_path)
    monkeypatch.setattr(kit_tool, "environment", lambda name: config)
    session = object()
    # T10.7: the approved registry record owns the value; np.toml is only its seed, so a seed change is not read.
    records = {item["id"]: dict(item) for item in config["use_cases"]}
    records["probe"]["tool_calls_per_hour"] = 7
    monkeypatch.setattr(kit_tool, "approved_use_case", lambda session, args, use_case_id: records[use_case_id])
    monkeypatch.setattr(kit_tool, "require_live_check", lambda session, environment_name: None)
    assert kit_tool.tool_rate_limit(session, Namespace(environment="np", use_case="sample2", tool="x___y")) == {
        "published": [], "reason": "the approved record sample2 sets no tool_calls_per_hour"}
    published = []
    monkeypatch.setattr(kit_tool, "approved_configuration", lambda session, args: {"shared_gateway": {
        "gateway_arn": "arn:aws:bedrock-agentcore:us-west-2:111122223333:gateway/aigp-np-gw-abcd1234",
        "clients": [{"application_ref": ref, "tools": [{"name": f"{name}-docs___search", "route_kind": "tool"}],
                     "agent_client": {"tools": [f"{name}-docs___search"]}}
                    for name, ref in (("probe", "application:probe"), ("sample2", "application:sample2"))]}})
    monkeypatch.setattr(kit_tool, "gateway_target_names", lambda session, approved: ["probe-docs", "sample2-docs"])
    monkeypatch.setattr(kit_tool, "publish_policies", lambda session, args, policies, **kw: published.extend(policies))
    policies = {"permit_probe_docs___search": SimpleNamespace(status="ACTIVE", status_reasons=())}
    engine = SimpleNamespace(policies=policies)
    monkeypatch.setattr(kit_tool, "live_register", lambda name: SimpleNamespace(require=lambda path, max_age: engine))
    kit_tool.tool_rate_limit(session, Namespace(environment="np", use_case="probe", tool="probe-docs___search"))
    assert kit_tool.use_case_record(config, "probe")["tool_calls_per_hour"] != 7
    assert len(published) == 1 and "&& n > 7" in published[0].statement  # probe's approved record value
    assert "principal is AgentCore::OAuthUser" in published[0].statement  # the CUSTOM_JWT Gateway's callers
    # DR38: refuse unless the permit is ACTIVE, nothing else is changing and no earlier rate limit failed
    for broken in ({"permit_probe_docs___search": SimpleNamespace(status="CREATING", status_reasons=())},
                   {**policies, "permit_other": SimpleNamespace(status="UPDATING", status_reasons=())},
                   {**policies, "tool_rate_limit_old": SimpleNamespace(status="CREATE_FAILED",
                                                                        status_reasons=("An internal error",))}):
        engine.policies = broken
        with pytest.raises(kit_tool.StepRefused, match="tool rate limit"):
            kit_tool.tool_rate_limit(session, Namespace(environment="np", use_case="probe", tool="probe-docs___search"))
    engine.policies = policies
    with pytest.raises(kit_tool.StepRefused, match="not an approved agent tool route"):  # another use case's tool
        kit_tool.tool_rate_limit(session, Namespace(environment="np", use_case="probe", tool="sample2-docs___search"))
    with pytest.raises(TypeError):  # no platform default
        tool_rate_limit_policy({}, "probe-docs___search", ["probe-docs"])


# --- T8.5c: the register snapshot, the hub and the kit pin read the use-case record --------------------------------

def _snapshot(commit="3" * 40, version=2):
    live = kit_tool.live_state()
    now = live.datetime(2026, 11, 19, tzinfo=live.UTC)
    item = {"document": {"S": json.dumps({"status": "approved", "version": version, "use_case": {
        "id": "probe", "use_case_ref": "use-case:probe", "application_ref": "application:probe",
        "kit": {"repository": "https://github.com/example-org/onboarding-agent.git", "commit": commit}},
        "grants": {"application": ["console-builder"], "environment": ["console-operator"]}})}}
    dynamodb = SimpleNamespace(query=lambda **_: {"Items": [item]})
    console = SimpleNamespace(outputs={"ConsoleStateTableName": "aigp-np-console-state"})
    return live, now, live.use_case_snapshot(dynamodb, console, now)


def test_the_register_snapshot_names_each_records_version_and_a_missing_record_refuses(tmp_path):
    live, now, records = _snapshot()
    register = live.Register(tmp_path / "np" / "live-state.json", "np", clock=lambda: now)
    register.set("use_cases.probe", records["probe"])
    assert register.use_case("probe").version == 2
    with pytest.raises(live.LiveStateError):
        register.use_case("sample2")


def test_a_hub_file_with_use_case_scope_is_refused():
    hub = {"scope_ref": "hub:np", "display_name": "np hub", "use_case_scope": {"application_ref": "application:probe"}}
    with pytest.raises(kit_tool.StepRefused, match="use_case_scope"):
        kit_tool.write_scopes(None, Namespace(hub_file=Path("np-hub-v68.json")), hub)


def test_a_kit_pin_change_in_the_record_needs_no_np_toml_edit():
    live, now, records = _snapshot(commit="4" * 40, version=3)
    pin = live.local_pins(hosting.environment_config("np"), now, records=records)["kit_pins"]["probe"]
    assert (pin.commit, pin.record_version) == ("4" * 40, 3) and PROBE_COMMIT != "4" * 40
