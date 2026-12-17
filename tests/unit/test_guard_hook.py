"""X-5: stack tiers, data-stack protection, the Guard hook template and its rule bundles (offline)."""

from __future__ import annotations

import copy
import fnmatch
import importlib.util
import json
import re
import shutil
import subprocess
import sys
import zipfile
from pathlib import Path

import pytest
from cfnlint.decode import decode

from agentic_harness_testing.aws_shapes import shaped

ROOT = Path(__file__).resolve().parents[2]
INFRA = ROOT / "apps/console/infra"
SPEC = importlib.util.spec_from_file_location("aigp_stack_protection", INFRA / "tools/stack_protection.py")
sp = importlib.util.module_from_spec(SPEC)
sys.modules[SPEC.name] = sp
SPEC.loader.exec_module(sp)

GUARD = shutil.which("cfn-guard")
needs_guard = pytest.mark.skipif(GUARD is None, reason="cfn-guard binary not installed")
# F23.3: the IAM tag character set (the same set common.guard enforces on literal tag values).
TAG_VALUE = re.compile(r"^[\w\s.:/=+\-@]*$")
# Stacks in account 111122223333 that are not ours to guard (other demos, shared resources).
NOT_NP = ("aigp-shared-gateway", "aigp-shared-gateway-execution", "aigp-shared-identity-pool",
          "aigp-console-shared-identity", "aigp-agentic-harness-packages", "onboarding-agent-source",
          "aigp-console-shared", "aigp-np", "other-demo-np-stack", "aigp-np2-console")


def _parsed(path: Path) -> dict:
    parsed, errors = decode(str(path))
    assert not errors, path
    return json.loads(json.dumps(parsed))


def _hooks() -> dict[str, dict]:
    spec = importlib.util.spec_from_file_location("aigp_guard_hook_render", INFRA / "tools/iam_render.py")
    render = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(render)
    resources = render.fold_environment(_parsed(INFRA / "templates/guard-hook.yaml"), "np")["Resources"]  # as np plans it
    return {name: body["Properties"] for name, body in resources.items()
            if body["Type"] == "AWS::CloudFormation::GuardHook"}


def _targeted(filters: dict, stack: str, own: str = "aigp-np-guard-hook") -> bool:
    """Hook stack-name filter semantics: Include matches and no Exclude matches (* and ? wildcards)."""
    names = filters["StackNames"]
    exclude = [own if item == {"Ref": "AWS::StackName"} else item for item in names.get("Exclude", [])]
    return (any(fnmatch.fnmatchcase(stack, item) for item in names["Include"])
            and not any(fnmatch.fnmatchcase(stack, item) for item in exclude))


def test_tag_census_every_template_has_one_valid_tier():
    config = sp.load()
    stems = {path.stem for path in (INFRA / "templates").glob("*.yaml")}
    assert set(config["templates"]) == stems
    for name in [*stems, *config["inline"]]:
        tags = sp.tier_tags(name, config)
        assert tags[sp.TIER_TAG] in sp.TIERS and all(TAG_VALUE.match(v) for v in tags.values())
    with pytest.raises(ValueError, match="No lifecycle tier"):
        sp.tier("unknown-template", config)


def test_stack_filter_targets_only_np_stacks_and_never_delete():
    hooks = _hooks()
    assert set(hooks) == {"StackGuardHook", "ResourceGuardHook"}
    np_stacks = ["aigp-np-console", "aigp-np-gw-foundation", "aigp-np-identity", "aigp-np-hookup",
                 "aigp-np-console-artifacts", "aigp-np-stage-dev"]
    do_not_delete = json.loads((INFRA / "config/shared-identity-do-not-delete.json").read_text())
    stack_items = [item["match"].split(":stack/")[1].split("/")[0]
                   for item in do_not_delete["items"] if item["kind"] == "cloudformation-stack"
                   and item.get("owner") != "aigp-np"]  # np's own retained stacks stay guarded
    for props in hooks.values():
        filters = props["StackFilters"]
        assert filters["FilteringCriteria"] == "ALL" and "StackRoles" not in filters
        assert filters["StackNames"]["Include"] == ["aigp-np-*"]
        assert "DELETE" not in props["TargetFilters"]["Actions"]
        assert all(_targeted(filters, name) for name in np_stacks)
        assert not any(_targeted(filters, name) for name in NOT_NP)
        assert not _targeted(filters, "aigp-np-guard-hook")  # the hook never guards its own stack
        for pattern in stack_items:  # the shared do-not-delete stacks (X-11) are never targeted
            assert not _targeted(filters, pattern.replace("*", "x")), pattern


@needs_guard
def test_template_guard_refuses_a_wider_filter_and_delete(tmp_path):
    rules = INFRA / "guard/guard-hook.guard"
    template = _parsed(INFRA / "templates/guard-hook.yaml")
    assert _guard(tmp_path, [rules], template) == 0
    wide = copy.deepcopy(template)
    wide["Resources"]["StackGuardHook"]["Properties"]["StackFilters"]["StackNames"]["Include"] = ["aigp-*"]
    assert _guard(tmp_path, [rules], wide) != 0
    delete = copy.deepcopy(template)
    delete["Resources"]["ResourceGuardHook"]["Properties"]["TargetFilters"]["Actions"].append("DELETE")
    assert _guard(tmp_path, [rules], delete) != 0


def _guard(tmp_path: Path, rules: list[Path], data: dict) -> int:
    path = tmp_path / "input.json"
    path.write_text(json.dumps(data))
    command = [GUARD, "validate", "--data", str(path), "--show-summary", "none"]
    for rule in rules:
        command += ["--rules", str(rule)]
    return subprocess.run(command, capture_output=True, text=True).returncode


def _bundle(tmp_path: Path) -> list[Path]:
    digests = sp.bundle(tmp_path / "bundle")
    assert digests == sp.bundle(tmp_path / "again")  # byte-stable, so the S3 version pins one content
    rules = tmp_path / "rules"
    with zipfile.ZipFile(tmp_path / "bundle/stack-rules.zip") as archive:
        assert sorted(archive.namelist()) == ["common.guard", "stack.guard"]
        archive.extractall(rules)
    return sorted(rules.glob("*.guard"))


@needs_guard
@pytest.mark.parametrize("template", sorted(p.name for p in (INFRA / "templates").glob("*.yaml")))
def test_stack_hook_passes_every_template_as_a_no_change_update(tmp_path, template):
    """Isolated rung: a re-deploy of any current template is not refused (live np stacks stay deployable)."""
    body = _parsed(INFRA / "templates" / template)
    assert _guard(tmp_path, _bundle(tmp_path), {**body, "Previous": body}) == 0
    assert _guard(tmp_path, _bundle(tmp_path), body) == 0  # create: no Previous


@needs_guard
def test_stack_hook_refuses_retain_to_delete(tmp_path):
    before = {"Resources": {"Data": {"Type": "AWS::S3::Bucket", "DeletionPolicy": "Retain",
                                     "UpdateReplacePolicy": "Retain", "Properties": {}}}}
    after = copy.deepcopy(before)
    after["Resources"]["Data"]["DeletionPolicy"] = "Delete"
    assert _guard(tmp_path, _bundle(tmp_path), {**after, "Previous": before}) != 0
    assert _guard(tmp_path, _bundle(tmp_path), {**before, "Previous": before}) == 0


PROTECTED = [
    ("AWS::DynamoDB::Table", {"DeletionProtectionEnabled": True}, {"DeletionProtectionEnabled": "false"}),
    ("AWS::DynamoDB::Table", {"PointInTimeRecoverySpecification": {"PointInTimeRecoveryEnabled": "true"}},
     {"PointInTimeRecoverySpecification": {"PointInTimeRecoveryEnabled": False}}),
    ("AWS::S3::Bucket", {"VersioningConfiguration": {"Status": "Enabled"}},
     {"VersioningConfiguration": {"Status": "Suspended"}}),
    ("AWS::Cognito::UserPool", {"DeletionProtection": "ACTIVE"}, {"DeletionProtection": "INACTIVE"}),
    ("AWS::RDS::DBCluster", {"DeletionProtection": True}, {}),
]


@needs_guard
@pytest.mark.parametrize(("kind", "before", "after"), PROTECTED)
def test_resource_hook_refuses_lowering_data_protection(tmp_path, kind, before, after):
    rules = [sp.RESOURCE_RULES]
    old = {"R": {"Type": kind, "Properties": before}}
    assert _guard(tmp_path, rules, {"Resources": {"R": {"Type": kind, "Properties": after}}, "Previous": old}) != 0
    assert _guard(tmp_path, rules, {"Resources": old, "Previous": old}) == 0
    assert _guard(tmp_path, rules, {"Resources": {"R": {"Type": kind, "Properties": after}}}) == 0  # create


@shaped("cloudformation")
class FakeCloudFormation:
    """Shape-checked fake CloudFormation client for termination protection and stack policy."""

    def __init__(self, protection=True):
        self.calls, self.policy, self.protection = [], None, protection

    def update_termination_protection(self, **kwargs):
        self.calls.append(("protect", kwargs))

    def set_stack_policy(self, **kwargs):
        self.calls.append(("policy", kwargs))
        self.policy = kwargs["StackPolicyBody"]

    def describe_stacks(self, StackName):
        return {"Stacks": [{"StackName": StackName, "EnableTerminationProtection": self.protection}]}

    def get_stack_policy(self, StackName):
        return {"StackPolicyBody": self.policy}


def test_data_stacks_get_termination_protection_and_a_stack_policy():
    cfn = FakeCloudFormation()
    assert sp.protect(cfn, "aigp-np-console", "console") is True
    assert cfn.calls[0] == ("protect", {"StackName": "aigp-np-console", "EnableTerminationProtection": True})
    deny = json.loads(cfn.policy)["Statement"][1]
    assert deny["Effect"] == "Deny" and deny["Action"] == ["Update:Replace", "Update:Delete"]
    assert "AWS::DynamoDB::Table" in deny["Condition"]["StringEquals"]["ResourceType"]
    stateless = FakeCloudFormation()
    assert sp.protect(stateless, "aigp-np-identity", "shared-identity") is False and stateless.calls == []
    with pytest.raises(RuntimeError, match="Read-back"):
        sp.protect(FakeCloudFormation(protection=False), "aigp-np-console", "console")
