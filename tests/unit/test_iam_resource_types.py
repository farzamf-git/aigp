"""IAM module gate: every Allow names an ARN of every resource type its action lists (AWS service reference).

np, 2026-11-12: ControlBundleOutboxRole held appconfig:CreateHostedConfigurationVersion on the configuration profile
only; the service reference lists application and configurationprofile, and AppConfig authorizes both, so the call
was AccessDenied on the application. For every role in apps/console/infra/templates, each granted action (all Allow
statements of the role together, every condition branch) must name, for each resource type the pinned slice
(iam-catalog/service-reference.json) lists, a matching ARN or ``*``, or have a reviewed entry in
iam-catalog/resource-type-exceptions.yaml. Stale exceptions fail (ratchet). Hermetic: no AWS, no network.
"""

from __future__ import annotations

import importlib.util
import json
import sys
from pathlib import Path
from typing import Any

import pytest
import yaml

from agentic_harness_delivery.iam.manifest.compiler import (
    _branches,
    _load_cloudformation,
    cloudformation_role_statements,
    statement_actions,
)

ROOT = Path(__file__).resolve().parents[2]
INFRA = ROOT / "apps/console/infra"
EXCEPTIONS = INFRA / "iam-catalog/resource-type-exceptions.yaml"
_spec = importlib.util.spec_from_file_location("aigp_resource_types", INFRA / "tools/resource_types.py")
rt = importlib.util.module_from_spec(_spec)
sys.modules[_spec.name] = rt
_spec.loader.exec_module(rt)
_render_spec = importlib.util.spec_from_file_location("resource_types_iam_render", INFRA / "tools/iam_render.py")
render = importlib.util.module_from_spec(_render_spec)
_render_spec.loader.exec_module(render)


def _entry(value: Any, resources: dict[str, Any]) -> tuple[str, Any]:
    """One Resource entry: ("pattern", Sub text or literal) or ("names", the names an opaque ARN carries)."""
    if isinstance(value, str):
        return "pattern", value
    if isinstance(value, dict) and "Fn::Sub" in value:
        body = value["Fn::Sub"]
        return "pattern", body if isinstance(body, str) else body[0]
    if isinstance(value, dict) and "Fn::Split" in value:
        return _entry(value["Fn::Split"][1], resources)
    if isinstance(value, dict) and ("Ref" in value or "Fn::GetAtt" in value):
        target = value.get("Ref") or value["Fn::GetAtt"]
        parts = target if isinstance(target, list) else str(target).split(".", 1)
        if len(parts) > 1 and parts[1] != "Arn":  # Table.StreamArn names the stream, not the table
            return "names", str(parts[1]).split(".")
        kind = (resources.get(parts[0]) or {}).get("Type")
        if kind == "AWS::Logs::LogGroup" and "Fn::GetAtt" in value:  # its Arn ends in ":*": the group's streams
            return "pattern", "arn:${AWS::Partition}:logs:${AWS::Region}:${AWS::AccountId}:log-group:${Name}:*"
        return "names", [parts[0], *([kind.rsplit("::", 1)[-1]] if isinstance(kind, str) else [])]
    return "names", []


def _covers(entry: tuple[str, Any], action: str, resource_type: str) -> bool:
    kind, value = entry
    if kind == "pattern":
        return value == "*" or any(rt.pattern_matches(value, item) for item in rt.formats(action, resource_type))
    return rt.name_matches(value, resource_type)


def violations(templates: dict[str, dict[str, Any]], reference: dict | None = None,
               one_of: frozenset[str] = frozenset()) -> set[tuple[str, str, str, str]]:
    """(template, role, action, missing resource type, "any-listed" or "unknown-action"). ``one_of``: actions whose
    required types are alternatives (the call acts on one of them), so one covered type is enough."""
    found: set[tuple[str, str, str, str]] = set()
    for template, resources in templates.items():
        for role, statements in cloudformation_role_statements(resources).items():
            granted: dict[str, list[tuple[str, Any]]] = {}
            for statement in statements:
                if statement.get("Effect", "Allow") != "Allow" or "NotResource" in statement:
                    continue
                entries = [_entry(item, resources) for item in _branches(statement.get("Resource", []))]
                for pattern in statement_actions(statement):
                    for action in rt.expand(pattern, reference) or [pattern]:
                        granted.setdefault(action, []).extend(entries)
            for action, entries in granted.items():
                types = rt.resource_types(action, reference)
                if types is None:
                    found.add((template, role, action, "unknown-action"))
                    continue
                if any(entry == ("pattern", "*") for entry in entries):
                    continue
                if not types:  # no resource type in the service reference: only Resource "*" ever matches
                    found.add((template, role, action, "resourceless"))
                    continue
                required = rt.required_types(action, reference)
                if action in one_of and any(_covers(entry, action, item) for item in required for entry in entries):
                    continue
                found.update((template, role, action, item) for item in required
                             if not any(_covers(entry, action, item) for entry in entries))
                if types and not required and not any(_covers(entry, action, item) for item in types
                                                      for entry in entries):
                    found.add((template, role, action, "any-listed"))
    return found


def _templates() -> dict[str, dict[str, Any]]:
    """Every template as host.py plans it: roles with a grants file are rendered from the catalog (T3.1, T3.5)."""
    return {path.stem: render.rendered(path, load=_load_cloudformation).get("Resources", {})
            for path in sorted((INFRA / "templates").glob("*.yaml"))}


def test_every_grant_names_each_resource_type_its_action_lists():
    body = yaml.safe_load(EXCEPTIONS.read_text(encoding="utf-8"))
    rows, alternatives = body["exceptions"], body["one_of"]
    assert all(str(row.get("reason", "")).strip() for row in rows + alternatives), "every exception needs a reason"
    assert all(str(row.get("doc", "")).startswith("https://docs.aws.amazon.com/") for row in alternatives)
    reviewed = {(row["template"], row["role"], row["action"], row["resource_type"]) for row in rows}
    one_of = frozenset(row["action"] for row in alternatives)
    found = violations(_templates(), one_of=one_of)
    assert sorted(one_of - {action for _, _, action, _ in violations(_templates())}) == [], \
        "stale one_of entries: remove them"
    assert sorted(found - reviewed) == [], "grant misses a resource type its action lists (add the ARN, or a " \
        "reviewed exception in iam-catalog/resource-type-exceptions.yaml; unknown-action: refresh the slice)"
    assert sorted(reviewed - found) == [], "stale resource-type exceptions: remove them"


def test_the_outbox_gap_fails_and_its_application_arn_closes_it():
    sub = "arn:${AWS::Partition}:appconfig:${AWS::Region}:${AWS::AccountId}:application/${App}"
    role = {"Type": "AWS::IAM::Role", "Properties": {"Policies": [{"PolicyDocument": {"Statement": [
        {"Effect": "Allow", "Action": "appconfig:CreateHostedConfigurationVersion",
         "Resource": [{"Fn::Sub": sub + "/configurationprofile/${Profile}"}]}]}}]}}
    assert violations({"t": {"Role": role}}) == {("t", "Role", "appconfig:CreateHostedConfigurationVersion",
                                                  "application")}
    role["Properties"]["Policies"][0]["PolicyDocument"]["Statement"][0]["Resource"].append({"Fn::Sub": sub})
    assert violations({"t": {"Role": role}}) == set()


def test_companion_arns_derive_the_application_for_the_live_simulation():
    profile = "arn:aws:appconfig:us-west-2:111122223333:application/7flcwsp/configurationprofile/p1"
    targets = rt.expand_targets(["appconfig:CreateHostedConfigurationVersion", "appconfig:StartDeployment"], profile)
    assert targets == {profile: ["appconfig:CreateHostedConfigurationVersion", "appconfig:StartDeployment"],
                       "arn:aws:appconfig:us-west-2:111122223333:application/7flcwsp":
                           ["appconfig:CreateHostedConfigurationVersion", "appconfig:StartDeployment"]}


def test_a_statement_s_action_is_simulated_only_on_its_own_resource_types():
    # hook-up TaskRole 2026-11-12: GetMemory was simulated on runtime/* (same statement), a false denial
    arn = "arn:aws:bedrock-agentcore:us-west-2:111122223333:"
    assert not rt.applies("bedrock-agentcore:GetMemory", arn + "runtime/*")
    assert rt.applies("bedrock-agentcore:GetMemory", arn + "memory/*")


def test_an_action_whose_types_are_alternatives_has_no_companion_arns():
    # kit 10 preflight 2026-11-12: InvokeModel on a profile was also simulated on provisioned-model, prompt-router, ...
    profile = "arn:aws:bedrock:us-west-2:111122223333:inference-profile/us.anthropic.claude-haiku-5-5"
    assert "bedrock:InvokeModel" in rt.one_of_actions()
    assert rt.companion_arns("bedrock:InvokeModel", profile) == []


def test_every_boundary_by_design_row_is_a_grant_of_its_role():
    """A boundary_by_design row the templates no longer grant is stale: remove it (ratchet)."""
    rows = yaml.safe_load(EXCEPTIONS.read_text(encoding="utf-8")).get("boundary_by_design") or []
    granted = {(role, action) for resources in _templates().values()
               for role, statements in cloudformation_role_statements(resources).items()
               for statement in statements if statement.get("Effect", "Allow") == "Allow"
               for action in statement_actions(statement)}
    assert rows and all(row["reason"].strip() for row in rows)
    assert [(row["role"], row["action"]) for row in rows if (row["role"], row["action"]) not in granted] == [], \
        "stale boundary_by_design rows: remove them"


def test_the_refresh_keeps_the_overlay_entries_and_the_committed_slice_holds_them():
    """A service the index lacks gets hand-kept entries from the overlay (no network). The overlay is empty since the
    index lists agent-registry (2026-12-07), so the merge is shown with one; the committed slice holds the real one."""
    service = {"Actions": [{"Name": "GetParameter", "Resources": [{"Name": "parameter"}]}],
               "Resources": [{"Name": "parameter", "ARNFormats": ["arn:${Partition}:ssm:${Region}:${Account}:parameter/${P}"]}]}
    pages = {rt.INDEX: [{"service": "ssm"}], rt.SOURCE.format(service="ssm"): service}
    texts = {rt.SAR_INDEX: '<a href="./list_ssm.html">AWS Systems Manager (ssm)</a>',
             rt.SAR + "list_ssm.html": '<span id="list_ssm-action-GetParameter"></span>'
                                       '<a href="#x-resource-parameter">parameter*</a></tbody>'}
    fetched = rt.build_slice({"ssm:GetParameter", "agent-registry:GetRegistry"}, pages.__getitem__, texts.__getitem__)
    assert "agent-registry:GetRegistry" not in fetched["actions"]
    overlay = {"actions": {"agent-registry:GetRegistry": ["registry"]},
               "required": {"agent-registry:GetRegistry": ["registry"]},
               "resources": {"agent-registry:registry": ["arn:${Partition}:bedrock-agentcore:${Region}:${Account}:registry/${RegistryId}"]}}
    merged = rt.with_overlay(fetched, overlay)
    assert merged["actions"]["ssm:GetParameter"] == ["parameter"]
    for section in ("actions", "required", "resources"):
        assert overlay[section].items() <= merged[section].items()
    real = json.loads(rt.OVERLAY.read_text(encoding="utf-8"))
    for section in ("actions", "required", "resources"):
        assert real[section].items() <= rt.load()[section].items(), "refresh the slice: the overlay changed"
    with pytest.raises(RuntimeError, match="remove them"):
        rt.with_overlay(merged, overlay)
