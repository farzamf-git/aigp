"""Every boto3 call the live-check tools make maps to an action the live-check role allows (IAM-2).

15 Nov 2026: after #292 replaced the role's NotAction allow with exact actions, the hand-kept ``call_sites`` list
missed iam:ListRoleTags (live_state.py refresh) and 23 more, and every live step failed. This scans the tools for
client calls instead. A method name is mapped through botocore only for services the file names as a literal, so a
match is a real call or a listed exclusion below.
"""
from __future__ import annotations

import fnmatch
import json
import pathlib
import re

import botocore.session
import yaml
from botocore import xform_name

ROOT = pathlib.Path(__file__).resolve().parents[2]
TOOLS = ROOT / "apps/console/infra/tools"
EXTRA = [ROOT / "sdk/runtime/src/agentic_harness/control_plane/registry/providers/aws/control.py"]
# Services and IAM prefixes are derived: every botocore service a scanned file names as a string literal, with the
# IAM prefix the AWS service reference slice holds for its operations (Cloud Control signs as cloudcontrolapi but
# authorizes as cloudformation:*; np 15 Nov missed cloudformation:GetResource because cloudcontrol was not listed).
REFERENCE = json.loads((ROOT / "apps/console/infra/iam-catalog/service-reference.json").read_text())["actions"]
# Operation -> the IAM action it authorizes as, where they differ (botocore name != action name).
ALIASES = {"s3:HeadObject": "s3:GetObject", "s3:ListObjectsV2": "s3:ListBucket", "s3:ListObjectVersions": "s3:ListBucketVersions",
           "s3:GetBucketEncryption": "s3:GetEncryptionConfiguration", "s3:GetPublicAccessBlock": "s3:GetBucketPublicAccessBlock",
           "lambda:Invoke": "lambda:InvokeFunction", "agent-registry:BatchGetDiscoverableRegistryRecord":
           "agent-registry:GetDiscoverableRegistryRecord", "dynamodb:TransactWriteItems": "dynamodb:PutItem"}
# Name matches that are not live-check calls (reason each).
EXCLUDED = {
    "iam:ListUsers": "cognito-idp list_users", "iam:ListGroups": "cognito-idp list_groups", "iam:GetGroup": "cognito-idp get_group",
    "iam:CreateGroup": "cognito-idp create_group", "iam:DeleteGroup": "cognito-idp delete_group",
    "xray:GetGroup": "cognito-idp get_group", "bedrock-agentcore:Evaluate": "wiring_preflight dp.evaluate (Python)",
    "bedrock:Converse": "np_acceptance direct-bedrock runs with an assumed persona's credentials, not the role's",
    "bedrock:InvokeModel": "as bedrock:Converse", "sns:Publish": "use_case_kit control.publish (registry)",
    "iam:TagOpenIDConnectProvider": "asset_inventory apply: owner-run tag remediation",
    "tag:TagResources": "asset_inventory apply: owner-run tag remediation",
    "appconfig:GetAccountSettings": "lambda get_account_settings", "apigateway:GetDeployment": "appconfig get_deployment",
    "apigateway:GetTags": "asset_inventory per-service get_tags dispatch (apigateway:GET)",
    "apigateway:TagResource": "asset_inventory apply: owner-run tag remediation",
    "lambda:ListAliases": "kms list_aliases (kms:ListAliases is allowed)",
    "bedrock-agentcore:GetRegistry": "agent-registry operation name; the GA registry is the agent-registry service",
    "bedrock-agentcore:GetRegistryRecord": "as bedrock-agentcore:GetRegistry",
    "agent-registry:UpdateRegistryRecordStatus": "the Control approver, never live-check (its DenyRegistryApproval)",
    "agent-registry:DeleteRegistryRecord": "SDK teardown, not a live-check tool path",
    "codeartifact:TagResource": "asset_inventory apply: owner-run tag remediation",
    "codeartifact:ListTagsForResource": "asset_inventory's codeartifact branch; codeartifact is outside the service "
                                        "reference slice (refresh it and grant when np holds a CodeArtifact asset)",
    "lambda:ListTagsForResource": "live_state/np_acceptance call logs and agent-registry list_tags_for_resource",
    "xray:ListTagsForResource": "live_state agent-registry and other services' list_tags_for_resource; refresh reads "
                                "xray only for the observability sources",
    "batch:ListTagsForResource": "np_acceptance names 'batch' as a run kind, not the AWS Batch client",
}
GENERIC = {"get", "list", "delete", "put", "update", "create", "describe", "send", "invoke", "close", "start", "stop", "wait",
           "search", "query", "scan", "publish", "evaluate"}


def _operations(services):
    session = botocore.session.get_session()
    by_operation: dict[str, set[str]] = {}
    for action in REFERENCE:
        prefix, _, operation = action.partition(":")
        by_operation.setdefault(operation, set()).add(prefix)
    table: dict[str, dict[str, str]] = {}
    for service in sorted(services & set(session.get_available_services())):
        model = session.get_service_model(service)
        signing = model.metadata.get("signingName") or model.endpoint_prefix
        prefixes = {item for op in model.operation_names if f"{signing}:{op}" not in REFERENCE
                    for item in by_operation.get(op, ()) if len(by_operation[op]) == 1}
        prefix = signing if any(f"{signing}:{op}" in REFERENCE for op in model.operation_names) or len(prefixes) != 1 \
            else prefixes.pop()
        table[service] = {xform_name(op): f"{prefix}:{op}" for op in model.operation_names}
    return table


def _scanned() -> dict[str, set[str]]:
    paths = [*sorted(TOOLS.glob("*.py")), *EXTRA]
    named = set().union(*(set(re.findall(r"[\"']([a-z0-9-]+)[\"']", path.read_text())) for path in paths))
    table, found = _operations(named), {}
    for path in paths:
        text = path.read_text()
        literals = set(re.findall(r"[\"']([a-z0-9-]+)[\"']", text))
        names = (set(re.findall(r"\.([a-z][a-z0-9_]+)\(", text)) | set(re.findall(r"[\"']([a-z]+_[a-z0-9_]+)[\"']", text))) - GENERIC
        for service, operations in table.items():
            if service not in literals:
                continue
            for name in names & set(operations):
                action = ALIASES.get(operations[name], operations[name])
                found.setdefault(action, set()).add(path.name)
    return found


def _allowed() -> list[str]:
    class Loader(yaml.SafeLoader):
        pass

    Loader.add_multi_constructor("!", lambda loader, _suffix, node: (
        loader.construct_scalar(node) if isinstance(node, yaml.ScalarNode) else
        loader.construct_sequence(node, deep=True) if isinstance(node, yaml.SequenceNode) else
        loader.construct_mapping(node, deep=True)))
    resources = yaml.load((ROOT / "apps/console/infra/templates/np-live-check-role.yaml").read_text(), Loader=Loader)["Resources"]
    documents = [item["PolicyDocument"] for item in resources["LiveCheckRole"]["Properties"].get("Policies", [])]
    documents += [item["Properties"]["PolicyDocument"] for name, item in resources.items()
                  if item["Type"] == "AWS::IAM::ManagedPolicy" and name.startswith("LiveCheckWork")]
    allowed = []
    for document in documents:
        statements = document["Statement"] if isinstance(document["Statement"], list) else [document["Statement"]]
        for statement in statements:
            if statement["Effect"] == "Allow":
                actions = statement.get("Action", [])
                allowed += [actions] if isinstance(actions, str) else [item for item in actions if isinstance(item, str)]
    return allowed


def test_every_live_check_tool_call_is_an_allowed_action():
    allowed = _allowed()
    missing = {action: sorted(files) for action, files in _scanned().items()
               if action not in EXCLUDED and not any(fnmatch.fnmatch(action.lower(), item.lower()) for item in allowed)}
    assert not missing, f"live-check tool calls the role does not allow (add them through the IAM catalog): {missing}"


def test_the_scan_finds_the_call_that_broke_np_on_15_nov():
    assert "live_state.py" in _scanned()["iam:ListRoleTags"]
