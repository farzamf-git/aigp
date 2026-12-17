"""The IAM renderer (apps/console/infra/tools/iam_render.py, T3.1): role policies come from the catalog when host.py
plans a template, and the renderer refuses grants it cannot trace. Hermetic: no AWS calls."""
from __future__ import annotations

import copy
import importlib.util
import sys
import tomllib
from pathlib import Path

import pytest
import yaml

ROOT = Path(__file__).resolve().parents[2]
TOOLS = ROOT / "apps/console/infra/tools"


def _module(name: str, path: Path):
    spec = importlib.util.spec_from_file_location(name, path)
    module = importlib.util.module_from_spec(spec)
    sys.modules[name] = module
    spec.loader.exec_module(module)
    return module


render = _module("render_iam_render", TOOLS / "iam_render.py")
hosting = _module("render_host", TOOLS / "host.py")


def load(path: Path):
    return yaml.load(path.read_text(encoding="utf-8"), Loader=hosting.CfnLoader)


def _catalog(tmp_path: Path, actions: list[str]) -> dict[str, Path]:
    requirements = tmp_path / "requirements.yaml"
    requirements.write_text(yaml.safe_dump({"version": "1", "requirements": [
        {"ref": "harness.t.read", "harness": "t", "description": "d", "actions": actions}]}))
    catalog = tmp_path / "catalog.yaml"
    catalog.write_text(yaml.safe_dump({"version": "1", "roles": [{
        "id": "t.Role", "name": "<generated Role>", "provisioner": "cloudformation",
        "definition_source": "t.yaml#Resources.Role", "requirements": ["harness.t.read"]}]}))
    return {"requirements": requirements, "catalog": catalog}


def _template() -> dict:
    return {"Parameters": {"Bucket": {"Type": "String"}}, "Conditions": {"On": {}}, "Resources": {
        "Role": {"Type": "AWS::IAM::Role", "Properties": {"Policies": [{"PolicyName": "Reads"}]}}}}


def _statements(template: dict) -> list:
    return template["Resources"]["Role"]["Properties"]["Policies"][0]["PolicyDocument"]["Statement"]


GRANT = {"Sid": "Reads", "Requirement": "harness.t.read", "Resource": {"Fn::Sub": "arn:aws:s3:::${Bucket}/*"}}


def test_a_new_action_in_the_catalog_reaches_the_rendered_role_with_no_template_edit(tmp_path):
    grants = {"role": "t.Role", "policies": {"Reads": [GRANT]}}
    (tmp_path / "before").mkdir()
    (tmp_path / "after").mkdir()
    before, after = _template(), _template()
    render.render_role(before, grants, **_catalog(tmp_path / "before", ["s3:GetObject"]))
    render.render_role(after, grants, **_catalog(tmp_path / "after", ["s3:GetObject", "s3:GetObjectVersion"]))
    assert _statements(before) == [{"Sid": "Reads", "Effect": "Allow", "Action": "s3:GetObject",
                                    "Resource": GRANT["Resource"]}]
    assert _statements(after)[0]["Action"] == ["s3:GetObject", "s3:GetObjectVersion"]


def test_a_conditional_grant_renders_as_a_condition_branch(tmp_path):
    grants = {"role": "t.Role", "policies": {"Reads": [{**GRANT, "If": "On"}]}}
    template = _template()
    render.render_role(template, grants, **_catalog(tmp_path, ["s3:GetObject"]))
    (statement,) = _statements(template)
    assert statement["Fn::If"][0] == "On" and statement["Fn::If"][2] == {"Ref": "AWS::NoValue"}


@pytest.mark.parametrize(("change", "cause"), [
    ({"NotAction": ["s3:PutObject"]}, "not grant keys"),
    ({"Effect": "Deny"}, "not grant keys"),
    ({"Action": ["s3:*"]}, "wildcard actions"),
    ({"Action": ["s3:PutObject"]}, "not actions of harness.t.read"),
    ({"Requirement": "harness.t.other"}, "not one the role holds"),
    ({"Resource": {"Ref": "Missing"}}, "unknown placeholders ['Missing']"),
    ({"Resource": {"Fn::Sub": "arn:aws:s3:::${Typo}/*"}}, "unknown placeholders ['Typo']"),
    ({"If": "Off"}, "unknown placeholders ['condition Off']"),
])
def test_the_renderer_refuses_grants_it_cannot_trace(tmp_path, change, cause):
    grants = {"role": "t.Role", "policies": {"Reads": [{**GRANT, **change}]}}
    with pytest.raises(render.RenderError, match=cause.replace("[", r"\[").replace("]", r"\]")):
        render.render_role(_template(), grants, **_catalog(tmp_path, ["s3:GetObject"]))


def test_the_renderer_refuses_a_hand_written_copy_an_ungranted_container_and_an_unused_requirement(tmp_path):
    paths = _catalog(tmp_path, ["s3:GetObject"])
    grants = {"role": "t.Role", "policies": {"Reads": [GRANT]}}
    written = _template()
    written["Resources"]["Role"]["Properties"]["Policies"][0]["PolicyDocument"] = {"Statement": []}
    with pytest.raises(render.RenderError, match="hand-written"):
        render.render_role(written, grants, **paths)
    extra = _template()
    extra["Resources"]["Role"]["Properties"]["Policies"].append({"PolicyName": "Other"})
    with pytest.raises(render.RenderError, match=r"\['Other'\] have no grants"):
        render.render_role(extra, grants, **paths)
    with pytest.raises(render.RenderError, match="no grant uses"):
        render.render_role(_template(), {"role": "t.Role", "policies": {"Reads": []}}, **paths)


def test_host_plans_the_console_api_role_from_the_catalog(tmp_path):
    """The real grants: console.yaml holds no Console API policy document; the planned template has them, and a
    catalog action added to a requirement a grant takes whole reaches the planned role."""
    raw = load(ROOT / "apps/console/infra/templates/console.yaml")
    planned = hosting.load_planned_template()
    resources = {name: body for name, body in planned["Resources"].items()
                 if {"Ref": "ConsoleApiRole"} in body.get("Properties", {}).get("Roles", [])}
    assert resources and all("PolicyDocument" not in raw["Resources"][name]["Properties"] for name in resources)
    assert all("PolicyDocument" in body["Properties"] for body in resources.values())
    harness = yaml.safe_load(render.REQUIREMENTS.read_text(encoding="utf-8"))
    changed = copy.deepcopy(harness)
    next(item for item in changed["requirements"] if item["ref"] == "harness.config.secret-read")["actions"].append(
        "secretsmanager:DescribeSecret")
    requirements = tmp_path / "harness.yaml"
    requirements.write_text(yaml.safe_dump(changed))
    template = render.rendered(ROOT / "apps/console/infra/templates/console.yaml", load=load,
                               requirements=requirements)
    managed = template["Resources"]["ConsoleStateDeliveryManagedPolicy"]["Properties"]["PolicyDocument"]["Statement"]
    cursor = next(item for item in managed if item.get("Sid") == "OnboardingCursorKey")
    assert cursor["Action"] == ["secretsmanager:GetSecretValue", "secretsmanager:DescribeSecret"]


def _managed(count: int, roles: int = 1) -> tuple[dict, dict]:
    """A role with ``roles`` managed containers; the first, Reads, gets ``count`` statements of one long bucket each."""
    resources = {"Role": {"Type": "AWS::IAM::Role", "Properties": {}}}
    policies = {}
    for index in range(roles):
        name = "Reads" if index == 0 else f"Other{index}"
        resources[name] = {"Type": "AWS::IAM::ManagedPolicy", "Condition": "On",
                           "Properties": {"Description": "d", "Roles": [{"Ref": "Role"}]}}
        policies[name] = [{**GRANT, "Sid": f"Reads{n}", "Resource": f"arn:aws:s3:::{'b' * 60}-{n}/*"}
                          for n in range(count if index == 0 else 1)]
    template = {"Parameters": {"Bucket": {"Type": "String"}}, "Conditions": {"On": {}}, "Resources": resources}
    return template, {"role": "t.Role", "policies": policies}


def test_packing_keeps_each_managed_policy_within_the_limit_with_stable_part_ids(tmp_path):
    paths = _catalog(tmp_path, ["s3:GetObject"])
    template, grants = _managed(120)
    render.render_role(template, grants, **paths)
    again, _ = _managed(120)
    render.render_role(again, grants, **paths)
    assert again == template  # the same grants pack the same way on every run
    parts = sorted(name for name in template["Resources"] if name.startswith("Reads"))
    assert parts == ["Reads", "ReadsPart2", "ReadsPart3"]
    assert all(template["Resources"][name]["Condition"] == "On" for name in parts)
    preflight = render._preflight()
    env = preflight.environment(template, {}, account="111122223333", region="us-west-2", stack="s")
    assert preflight.policy_size_failures(template, env) == []
    sids = [s["Sid"] for name in parts for s in template["Resources"][name]["Properties"]["PolicyDocument"]["Statement"]]
    assert sids == [f"Reads{n}" for n in range(120)]  # grants order, nothing lost
    # One statement in the last part changes: the earlier parts and every part id stay as they were.
    changed_template, changed = _managed(120)
    changed["policies"]["Reads"][-1]["Resource"] += "-v2"
    render.render_role(changed_template, changed, **paths)
    assert sorted(n for n in changed_template["Resources"] if n.startswith("Reads")) == parts
    assert [changed_template["Resources"][n] for n in parts[:2]] == [template["Resources"][n] for n in parts[:2]]


def test_packing_refuses_a_statement_over_the_limit_alone_and_a_role_over_the_managed_policy_count(tmp_path):
    paths = _catalog(tmp_path, ["s3:GetObject"])
    template, grants = _managed(1)
    grants["policies"]["Reads"][0]["Resource"] = [f"arn:aws:s3:::{'b' * 60}-{n}/*" for n in range(100)]
    with pytest.raises(render.RenderError, match="Reads0 alone is"):
        render.render_role(template, grants, **paths)
    most = render._preflight().iam_limit("AWS::IAM::Role", "managed_policies")
    template, grants = _managed(1, roles=most + 1)
    with pytest.raises(render.RenderError, match=f"{most + 1} managed policies, over IAM's {most}"):
        render.render_role(template, grants, **paths)


def test_a_key_grant_takes_its_action_and_condition_from_its_matrix_row_and_refuses_a_second_owner(tmp_path):
    """T3.2: one kms-access-matrix row owns a key use on both sides; a bare parameter name in it renders as its Ref."""
    (tmp_path / "t.Key.yaml").write_text(yaml.safe_dump({"rows": [{
        "principal": "Role", "role_sid": "Reads", "operations": ["kms:Decrypt"],
        "conditions": {"ArnLike": {"kms:EncryptionContext:aws:s3:arn": "Bucket"}}}]}))
    paths = {**_catalog(tmp_path, ["kms:Decrypt"]), "matrix": tmp_path}
    grant = {**GRANT, "KeyRow": "t.Key"}
    template = _template()
    render.render_role(template, {"role": "t.Role", "policies": {"Reads": [grant]}}, **paths)
    (statement,) = _statements(template)
    assert (statement["Action"], statement["Condition"]) == (
        "kms:Decrypt", {"ArnLike": {"kms:EncryptionContext:aws:s3:arn": {"Ref": "Bucket"}}})
    for change, cause in [({"Action": "kms:Decrypt"}, "matrix row owns the key operations"),
                          ({"Condition": {}}, "the row owns them"), ({"Sid": "Other"}, "0 rows in t.Key"),
                          ({"KeyRow": "t.Missing"}, "no kms-access-matrix file")]:
        with pytest.raises(render.RenderError, match=cause):
            render.render_role(_template(), {"role": "t.Role", "policies": {"Reads": [{**grant, **change}]}}, **paths)


def test_host_plans_the_hook_up_roles_from_the_catalog(tmp_path):
    """T3.5: the hook-up and stage role templates hold no policy document; the np steps plan them rendered, and a
    catalog change reaches the plan (an action taken out of a requirement refuses it)."""
    config = tomllib.loads((ROOT / "apps/console/infra/config/np.toml").read_text(encoding="utf-8"))
    for step, roles in {"np-hookup": ("TaskRole", "FlowRole"), "np-stage-service-role": ("StageServiceRole",)}.items():
        path = ROOT / config["stack_steps"][step]["template"]
        raw, planned = load(path), hosting.load_step_template(config["stack_steps"][step], "np")
        for role in roles:
            assert all("PolicyDocument" not in item for item in raw["Resources"][role]["Properties"]["Policies"])
            assert all(item["PolicyDocument"]["Statement"] for item in planned["Resources"][role]["Properties"]["Policies"])
    harness = yaml.safe_load(render.REQUIREMENTS.read_text(encoding="utf-8"))
    next(item for item in harness["requirements"] if item["ref"] == "harness.packages.promote-release")["actions"].remove(
        "kms:Verify")
    requirements = tmp_path / "harness.yaml"
    requirements.write_text(yaml.safe_dump(harness))
    with pytest.raises(render.RenderError, match="VerifyKitSignature"):
        render.rendered(ROOT / "apps/console/infra/templates/hookup-flow.yaml", load=load, requirements=requirements)


def test_the_hook_up_doctor_reads_a_cmk_memory_with_describe_key_only_through_agentcore():
    """GetMemory on a customer managed key memory calls kms:DescribeKey as the caller (CloudTrail np 2026-12-08)."""
    config = tomllib.loads((ROOT / "apps/console/infra/config/np.toml").read_text(encoding="utf-8"))
    planned = hosting.load_step_template(config["stack_steps"]["np-hookup"], "np")
    (statement,) = [item for policy in planned["Resources"]["TaskRole"]["Properties"]["Policies"]
                    for item in policy["PolicyDocument"]["Statement"] if item.get("Sid") == "DoctorMemoryKey"]
    assert {"kms:Decrypt", "kms:DescribeKey", "kms:GenerateDataKey"} <= set(statement["Action"])
    assert statement["Condition"]["StringEquals"]["kms:ViaService"] == {
        "Fn::Sub": "bedrock-agentcore.${AWS::Region}.${AWS::URLSuffix}"}
    assert statement["Condition"]["StringEquals"]["aws:ResourceTag/aigp:component"] == "use-case-key"


def test_the_stage_role_allows_vended_log_delivery_on_the_use_cases_memory():
    """CloudWatch Logs authorizes the kit's MemoryLogSource on memory/* (np dev hook-ups of 2026-12-09 were denied on
    memory/*, so a per-prefix ARN never matches)."""
    config = tomllib.loads((ROOT / "apps/console/infra/config/np.toml").read_text(encoding="utf-8"))
    planned = hosting.load_step_template(config["stack_steps"]["np-stage-service-role"], "np")
    resources = [resource for policy in planned["Resources"]["StageServiceRole"]["Properties"]["Policies"]
                 for item in policy["PolicyDocument"]["Statement"]
                 if "bedrock-agentcore:AllowVendedLogDeliveryForResource" in (
                     [item["Action"]] if isinstance(item["Action"], str) else item["Action"])
                 for resource in (item["Resource"] if isinstance(item["Resource"], list) else [item["Resource"]])]
    assert {"Fn::Sub": "arn:${AWS::Partition}:bedrock-agentcore:${AWS::Region}:${AWS::AccountId}:memory/*"} in resources


def _tokens(tmp_path: Path, server: str, names: list[str]) -> Path:
    path = tmp_path / "aigp-tokens.yaml"
    path.write_text(yaml.safe_dump({"platform_scopes": [{"resource_server": server, "scopes": [
        {"name": name, "description": f"{name} access"} for name in names]}, {"resource_server": "aigp-gateway",
        "scopes": [{"name": "invoke", "description": "gateway invoke"}]}]}))
    return path


def test_platform_scopes_reach_the_planned_console_template_from_the_token_catalog(tmp_path):
    """T4.2: a scope change in the token catalog reaches the planned Console stack with no template edit."""
    path = ROOT / "apps/console/infra/templates/console.yaml"
    template = render.render(load(path), path.stem, load=load, tokens=_tokens(tmp_path, "aigp-x", ["console"]))
    resources = template["Resources"]
    assert template["Parameters"]["RequiredOAuthScope"]["Default"] == "aigp-x/console"
    assert resources["ConsoleResourceServer"]["Properties"]["Identifier"] == "aigp-x"
    assert resources["ConsoleResourceServer"]["Properties"]["Scopes"] == [
        {"ScopeName": "console", "ScopeDescription": "console access"}]
    assert resources["ConsoleUserPoolClient"]["Properties"]["AllowedOAuthScopes"][-1] == "aigp-x/console"
    assert "Aigp::" not in yaml.safe_dump(template)



def test_platform_scopes_reach_the_planned_shared_identity_template_from_the_token_catalog(tmp_path):
    """T4.2: a scope description change in the token catalog reaches the planned shared identity stack."""
    path = ROOT / "apps/console/infra/templates/shared-identity.yaml"
    template = render.render(load(path), path.stem, load=load,
                             tokens=_tokens(tmp_path, "aigp", ["console", "invoke", "runtime"]))
    with_invoke, without = template["Resources"]["ResourceServer"]["Properties"]["Scopes"]["Fn::If"][1:]
    assert with_invoke == [{"ScopeName": name, "ScopeDescription": f"{name} access"}
                           for name in ("console", "invoke", "runtime")]
    assert without == [{"ScopeName": "console", "ScopeDescription": "console access"}]
    (tmp_path / "less").mkdir()  # its own path: the catalog read is cached per path
    with pytest.raises(render.RenderError, match="'runtime' is not a platform scope"):
        render.render(load(path), path.stem, load=load, tokens=_tokens(tmp_path / "less", "aigp", ["console", "invoke"]))

def test_the_gateway_resource_server_of_the_planned_shared_services_template_comes_from_the_token_catalog(tmp_path):
    """T4.2: the catalog's second server (aigp-gateway) fills shared-services; a bare name stays the first server's."""
    path = ROOT / "apps/console/infra/templates/shared-services.yaml"
    template = render.render(load(path), path.stem, load=load, tokens=_tokens(tmp_path, "aigp", ["invoke"]))
    server = template["Resources"]["GatewayResourceServer"]["Properties"]
    assert (server["Identifier"], server["Scopes"]) == ("aigp-gateway", [
        {"ScopeName": "invoke", "ScopeDescription": "gateway invoke"}])
    assert render.render_scopes({"Aigp::Scope": "invoke"}, tokens=_tokens(tmp_path, "aigp", ["invoke"])) == "aigp/invoke"


@pytest.mark.parametrize("marker", [{"Aigp::Scope": "invoke"}, {"Aigp::Scope": "aigp-other/console"},
                                    {"Aigp::ScopeEntry": "aigp-gateway/console"}, {"Aigp::Scopes": "console"},
                                    {"Aigp::Scope": "console", "Extra": 1}, {"Aigp::ScopeEntry": ["console"]}])
def test_a_scope_the_catalog_does_not_list_fails_the_plan(tmp_path, marker):
    with pytest.raises(render.RenderError, match="not a platform scope"):
        render.render_scopes({"Resources": {"Client": {"Properties": {"AllowedOAuthScopes": [marker]}}}},
                             tokens=_tokens(tmp_path, "aigp", ["console"]))


def test_a_key_tag_reaches_the_planned_key_template_from_its_matrix_file(tmp_path):
    """The kms-access-matrix file owns the key's tag values: a change there reaches the planned use-case key stack;
    a tag key the file does not list fails the plan."""
    matrix = tmp_path / "matrix"
    matrix.mkdir()
    (matrix / "use-case-key.UseCaseKey.yaml").write_text(yaml.safe_dump({"tags": {"aigp:component": "renamed-key"}}))
    path = ROOT / "apps/console/infra/templates/use-case-key.yaml"

    template = render.render(load(path), path.stem, load=load, matrix=matrix)
    tags = template["Resources"]["UseCaseKey"]["Properties"]["Tags"]
    assert {"Key": "aigp:component", "Value": "renamed-key"} in tags
    with pytest.raises(render.RenderError, match="is not a tag"):
        render.render_key_tags({"Tags": [{"Value": {"Aigp::KeyTag": "aigp:other"}}]}, stem=path.stem, matrix=matrix)
