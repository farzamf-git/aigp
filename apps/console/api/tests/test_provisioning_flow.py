"""The Control provisioning flow's task steps (T8.13): the pinned template, the record's values, the change-set
digest the Controller approves. Hermetic: an in-memory reader and maps, no AWS calls."""
from __future__ import annotations

import hashlib
import json
from datetime import UTC, datetime
from pathlib import Path

import pytest
import yaml

from apps.console.api.tests.aws_shapes import shaped
from aigp_console_api.onboarding import provisioning_lambda as provisioning
from aigp_console_api.use_case_registry import Kit, UseCase, UseCaseGrants, UseCaseRecord

BINDING = Path(__file__).resolve().parents[2] / "infra/use-case-binding.yaml"
KEY = "arn:aws:kms:ap-southeast-2:111122223333:key/11111111-2222-3333-4444-555555555555"
PLATFORM = {"PrimaryModelId": "us.anthropic.primary-v1", "FallbackModelId": "us.anthropic.fallback-v1",
            "PermissionsBoundaryArn": "arn:aws:iam::111122223333:policy/aigp-np-boundary",
            "NpGatewayKeyArn": KEY, "ConsoleKeyArn": KEY, "UserPoolId": "ap-southeast-2_Abc123",
            "ResourceServerIdentifier": "aigp-np", "MonthlyLimitUsd": "7", "ActionThresholdPercent": "9",
            "ApproverEmail": "owner@example.com"}


class _Loader(yaml.SafeLoader):
    pass


_Loader.add_multi_constructor("!", lambda loader, suffix, node: None)
# The rendered template's Parameters are the source file's (composition only adds Resources).
DECLARED = yaml.load(BINDING.read_text(encoding="utf-8"), Loader=_Loader)["Parameters"]
TEMPLATE = json.dumps({"Parameters": DECLARED}).encode()
STAGES = [name.removesuffix("StageRoleName").lower() for name in DECLARED if name.endswith("StageRoleName")]  # the hub's
PIN = {"bucket": "aigp-np-templates", "key": "use-case-binding.json", "version_id": "pinned-v1",
       "sha256": hashlib.sha256(TEMPLATE).hexdigest()}


class _Reader:
    def read(self, pin):
        assert pin["version_id"] == PIN["version_id"]
        return TEMPLATE


def _record(use_case_id="uc2", version=1):
    use_case = UseCase(id=use_case_id, use_case_ref=f"use-case:{use_case_id}",
                       application_ref=f"application:{use_case_id}", display_name="Scratch",
                       try_agent_target="kit:dev/Agent.Arn", generator="bundle-v1",
                       kit=Kit(repository="https://example.com/kit.git", commit="a" * 40, path="kit"))
    return UseCaseRecord(use_case=use_case, environments=("np",), grants=UseCaseGrants(), version=version,
                         status="approved", reason="scratch", prepared_by="a", prepared_at=datetime(2026, 11, 19, tzinfo=UTC),
                         resource_prefixes={stage: f"uctwo{stage}" for stage in STAGES},
                         budget_role_names=("uctwo-runtime-role",))


def _deps(**records):
    return provisioning.Deps(records=records or {"uc2": _record()}, plans={}, reader=_Reader(), template_pin=PIN,
                             platform=PLATFORM, environment="np")


def test_a_pinned_template_is_planned_from_the_record_and_any_other_version_refused():
    plan = provisioning.dispatch({"step": "plan", "use_case_id": "uc2", "version": 1}, _deps())
    values = {item["ParameterKey"]: item["ParameterValue"] for item in plan["parameters"]}
    assert plan["stack_name"] == "aigp-np-uc-uc2" and plan["template_url"].endswith("?versionId=pinned-v1")
    assert all(values[f"{stage.capitalize()}StageRoleName"] == f"aigp-np-stage-uc2-{stage}"
               and values[f"{stage.capitalize()}ResourcePrefix"] == f"uctwo{stage}" for stage in STAGES)
    with pytest.raises(provisioning.TemplateNotPinned, match="other-v2 is not the pinned pinned-v1"):
        provisioning.dispatch({"step": "plan", "use_case_id": "uc2", "version": 1,
                               "template_version_id": "other-v2"}, _deps())


def test_the_binding_change_set_carries_the_tag_policy_stack_tags():
    policy = json.loads((Path(__file__).resolve().parents[2] / "infra/guard/tag-policy.json").read_text())
    tags = {tag["Key"]: tag["Value"] for tag in
            provisioning.dispatch({"step": "plan", "use_case_id": "uc2", "version": 1}, _deps())["tags"]}
    assert set(policy["required_tags"]) <= set(tags) and tags["aigp:environment"] == "np"
    assert all(tags[key] == rule["value"] for key, rule in policy["required_tags"].items() if "value" in rule)


def test_a_change_set_waits_for_the_controller_to_approve_its_exact_digest():
    deps = _deps()
    add = [{"ResourceChange": {"LogicalResourceId": "KeyUseCaseKey", "ResourceType": "AWS::KMS::Key",
                               "Action": "Add", "Replacement": "False", "Details": []}}]
    event = {"step": "review", "use_case_id": "uc2", "version": 1, "task_token": "token-1",
             "change_set": {"ChangeSetId": "arn:aws:cloudformation:cs/uc-uc2-v1", "StackName": "aigp-uc-uc2",
                            "Changes": add}}
    digest = provisioning.dispatch(event, deps)["digest"]
    with pytest.raises(provisioning.PlanRefused, match="no pending"):
        provisioning.approve_plan(deps.plans, "uc2", "sha256:" + "0" * 64)
    assert provisioning.approve_plan(deps.plans, "uc2", digest).task_token == "token-1"
    replace = [{"ResourceChange": {**add[0]["ResourceChange"], "Action": "Modify", "Replacement": "True"}}]
    with pytest.raises(provisioning.PlanRefused, match="KeyUseCaseKey would be replaced"):
        provisioning.dispatch({**event, "change_set": {"ChangeSetId": "cs-2", "Changes": replace}}, deps)


def test_two_plans_with_the_same_changes_but_different_values_never_share_a_digest():
    add = [{"ResourceChange": {"LogicalResourceId": "KeyUseCaseKey", "ResourceType": "AWS::KMS::Key",
                               "Action": "Add", "Replacement": "False", "Details": []}}]
    digests = set()
    for use_case_id in ("uc2", "uc3"):
        plan = provisioning.dispatch({"step": "plan", "use_case_id": use_case_id, "version": 1},
                                     _deps(**{use_case_id: _record(use_case_id)}))
        change_set = {"ChangeSetId": f"cs-{use_case_id}", "StackName": plan["stack_name"], "Changes": add,
                      "Parameters": plan["parameters"], "Tags": plan["tags"]}
        digests.add(provisioning.dispatch({"step": "review", "use_case_id": use_case_id, "version": 1,
                                           "task_token": "t", "change_set": change_set}, _deps())["digest"])
    assert len(digests) == 2


MATRIX = BINDING.parent / "kms-access-matrix/use-case-key.UseCaseKey.yaml"
KEY_TAG = yaml.safe_load(MATRIX.read_text(encoding="utf-8"))["tags"]["aigp:component"]  # the matrix owns it
STACK_ID = "arn:aws:cloudformation:ap-southeast-2:111122223333:stack/aigp-np-uc-uc2/abc"
BODY = {**json.loads(TEMPLATE), "Resources": {
    "KeyUseCaseKey": {"Type": "AWS::KMS::Key", "Properties": {"Tags": [
        {"Key": "aigp:component", "Value": KEY_TAG}, {"Key": "aigp:use-case-ref", "Value": {"Ref": "UseCaseRef"}}]}},
    "AgentAgentMachineClient": {"Type": "AWS::Cognito::UserPoolClient", "Properties": {}}}}


@shaped("cloudformation")
class _Stacks:
    def __init__(self, resources):
        self.resources = resources

    def describe_stacks(self, StackName):
        return {"Stacks": [{"StackId": STACK_ID, "StackName": StackName, "StackStatus": "CREATE_COMPLETE",
                            "Outputs": [{"OutputKey": "KeyArn", "OutputValue": KEY}]}]}

    def describe_stack_resources(self, StackName):
        return {"StackResources": self.resources}


def _read_back(resources, live_tags):
    deps = _deps()
    deps.reader = type("R", (), {"read": lambda self, pin: json.dumps(BODY).encode()})()
    deps.stacks, deps.tags = _Stacks(resources), lambda kind, physical_id, stack_id: live_tags[physical_id]
    changes = [{"ResourceChange": {"LogicalResourceId": name, "ResourceType": body["Type"], "Action": "Add",
                                   "Replacement": "False"}} for name, body in BODY["Resources"].items()]
    deps.plans["uc2"] = provisioning.BindingPlan(use_case_id="uc2", version=1, change_set_id="cs-1",
                                                 digest="sha256:" + "a" * 64, stack_name="aigp-uc-uc2", parameters=(),
                                                 tags=(), template_sha256="b" * 64, changes=tuple(changes),
                                                 task_token="t")
    event = {"step": "read_back", "use_case_id": "uc2", "version": 1,
             "approval": {"digest": "sha256:" + "a" * 64, "approved_by": "controller"},
             "parameters": [{"ParameterKey": "UseCaseRef", "ParameterValue": "use-case:uc2"}]}
    return deps, event


def _resource(name, kind, physical_id):
    return {"LogicalResourceId": name, "ResourceType": kind, "PhysicalResourceId": physical_id,
            "ResourceStatus": "CREATE_COMPLETE"}


def test_a_clean_read_back_writes_a_provisioned_receipt_for_the_record_version():
    resources = [_resource("KeyUseCaseKey", "AWS::KMS::Key", "key-1"),
                 _resource("AgentAgentMachineClient", "AWS::Cognito::UserPoolClient", "client-1")]
    deps, event = _read_back(resources, {"key-1": {"aigp:component": KEY_TAG, "aigp:use-case-ref": "use-case:uc2"}})
    result = provisioning.dispatch(event, deps)
    receipt = deps.receipts[result["receipt"]]
    assert result["status"] == receipt.status == "PROVISIONED" and not receipt.mismatches
    assert receipt.version == 1 and receipt.approved_by == "controller" and receipt.template["version_id"] == "pinned-v1"
    assert receipt.stack_id == STACK_ID and receipt.outputs["KeyArn"] == KEY


def test_a_read_back_mismatch_fails_closed_naming_the_aws_values():
    resources = [_resource("KeyUseCaseKey", "AWS::KMS::Key", "key-1")]  # the client is missing
    deps, event = _read_back(resources, {"key-1": {"aigp:component": KEY_TAG}})  # untagged for the use case
    with pytest.raises(provisioning.ReadBackMismatch) as error:
        provisioning.dispatch(event, deps)
    assert "AgentAgentMachineClient: planned AWS::Cognito::UserPoolClient, not in stack aigp-np-uc-uc2" in str(error.value)
    assert "KeyUseCaseKey (key-1): live tags {'aigp:use-case-ref': None}" in str(error.value)
    assert deps.receipts["uc2@000001"].status == "NOT_PROVISIONED"
    with pytest.raises(provisioning.ReadBackMismatch, match="no approved binding plan"):
        provisioning.dispatch({**event, "approval": {"digest": "sha256:" + "b" * 64}}, deps)
