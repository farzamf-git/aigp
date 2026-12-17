"""Negative fixtures for the template gate (tools/check_cfn.py): each guard rule must fail."""

from __future__ import annotations

import copy
import importlib.util
import json
import shutil
import sys
from pathlib import Path

import pytest
from cfnlint.decode import decode

ROOT = Path(__file__).resolve().parents[2]
SPEC = importlib.util.spec_from_file_location("aigp_check_cfn", ROOT / "tools/check_cfn.py")
check = importlib.util.module_from_spec(SPEC)
sys.modules[SPEC.name] = check
SPEC.loader.exec_module(check)

GUARD = shutil.which("cfn-guard")
needs_guard = pytest.mark.skipif(GUARD is None, reason="cfn-guard binary not installed")
GUARDS = check.INFRA / "guard"


def _template(name: str) -> dict:
    """A template as host.py plans it (catalog-rendered roles filled, tools/iam_render.py)."""
    path = check.INFRA / "templates" / f"{name}.yaml"
    parsed, errors = decode(str(path))
    assert not errors
    return json.loads(json.dumps(check._renderer().render(parsed, path.stem, load=lambda item: decode(str(item))[0])))


def _run(tmp_path: Path, name: str, template: dict, guard: str | None = None) -> list[str]:
    guards = tmp_path / "guard"
    guards.mkdir(exist_ok=True)
    shutil.copy(GUARDS / check.COMMON_GUARD, guards)
    own = guards / f"{name}.guard"
    if guard is None:
        shutil.copy(GUARDS / f"{name}.guard", own)
    else:
        own.write_text(guard)
    path = tmp_path / f"{name}.yaml"
    path.write_text(json.dumps(template))
    return check.check_template(path, guards, GUARD)


MINIMAL = {"AWSTemplateFormatVersion": "2010-09-09", "Resources": {}}
EMPTY_GUARD = "rule empty_own_guard { Resources exists }\n"
TAGS = [{"Key": "aigp:component", "Value": "gateway"}]
TABLE = {
    "Type": "AWS::DynamoDB::Table",
    "DeletionPolicy": "RetainExceptOnCreate",
    "UpdateReplacePolicy": "Retain",
    "Properties": {
        "TableName": "aigp-fixture",
        "BillingMode": "PAY_PER_REQUEST",
        "AttributeDefinitions": [{"AttributeName": "pk", "AttributeType": "S"}],
        "KeySchema": [{"AttributeName": "pk", "KeyType": "HASH"}],
        "Tags": TAGS,
    },
}


def _with(resources: dict) -> dict:
    return {**MINIMAL, "Resources": resources}


@needs_guard
def test_compliant_fixture_passes(tmp_path):
    assert _run(tmp_path, "fixture", _with({"Table": TABLE}), EMPTY_GUARD) == []


@pytest.mark.finding("F7.1")
@pytest.mark.finding("F23.3")
@pytest.mark.finding("F23.4")
@needs_guard
@pytest.mark.parametrize(
    ("rule", "resource"),
    [
        (
            "kms_keys_state_retention",
            {
                "Type": "AWS::KMS::Key",
                "Properties": {"KeyPolicy": {"Version": "2012-10-17", "Statement": []}},
            },
        ),
        (
            "durable_tables_have_no_physical_ttl",
            {
                **TABLE,
                "Properties": {
                    **TABLE["Properties"],
                    "TimeToLiveSpecification": {"AttributeName": "expires", "Enabled": True},
                },
            },
        ),
        ("fixed_name_resources_retain_except_on_create", {**TABLE, "DeletionPolicy": "Retain"}),
        (
            "ecr_repositories_have_immutable_tags",
            {"Type": "AWS::ECR::Repository", "Properties": {"ImageTagMutability": "MUTABLE"}},
        ),
        (
            "tag_values_use_iam_character_set",
            {
                **TABLE,
                "Properties": {
                    **TABLE["Properties"],
                    "Tags": [{"Key": "aigp:component", "Value": "gateway;drop"}],
                },
            },
        ),
    ],
)
def test_each_common_guard_rule_fails_its_negative_fixture(tmp_path, rule, resource):
    findings = _run(tmp_path, "fixture", _with({"Resource": resource}), EMPTY_GUARD)
    assert any(rule in finding for finding in findings), findings


@needs_guard
def test_shared_identity_guard_refuses_a_new_pool_and_long_tokens(tmp_path):
    template = _template("shared-identity")
    assert _run(tmp_path, "shared-identity", template) == []
    pool = copy.deepcopy(template)
    pool["Resources"]["NewPool"] = {"Type": "AWS::Cognito::UserPool", "Properties": {}}
    assert any("existing_pool_only" in f for f in _run(tmp_path, "shared-identity", pool))
    tokens = copy.deepcopy(template)
    tokens["Resources"]["BrowserClient"]["Properties"]["AccessTokenValidity"] = 60
    assert any(
        "public_code_flow_browser_client" in f for f in _run(tmp_path, "shared-identity", tokens)
    )


@needs_guard
def test_binding_guard_refuses_a_browser_flow_and_an_unretained_signing_key(tmp_path):
    template = _template("application-service-binding")
    assert _run(tmp_path, "application-service-binding", template) == []
    client = copy.deepcopy(template)
    client["Resources"]["MachineClient"]["Properties"]["AllowedOAuthFlows"] = ["code"]
    findings = _run(tmp_path, "application-service-binding", client)
    assert any("machine_only_workload_client" in f for f in findings)
    key = copy.deepcopy(template)
    key["Resources"]["SourceSigningKey"]["DeletionPolicy"] = "Delete"
    findings = _run(tmp_path, "application-service-binding", key)
    assert any("retained_signing_key" in f for f in findings)


@needs_guard
def test_use_case_guard_refuses_lambda_or_pass_role_grants_outside_the_own_prefix(tmp_path):
    name = "use-case-dedicated-services"
    template = _template(name)
    assert _run(tmp_path, name, template) == []
    statements = template["Resources"]["CloudFormationServiceRole"]["Properties"]["Policies"][0]["PolicyDocument"]["Statement"]
    index = {item["Sid"]: position for position, item in enumerate(statements)}
    cases = [
        ("OwnFunctions", "Resource", {"Fn::Sub": "arn:${AWS::Partition}:lambda:${AWS::Region}:${AWS::AccountId}:function:other-*"},
         "deploy_role_lambda_grants_use_the_own_prefix"),
        ("OwnFunctions", "Action", ["lambda:*"], "deploy_role_lambda_grants_use_the_own_prefix"),
        ("PassOwnRoles", "Resource", {"Fn::Sub": "arn:${AWS::Partition}:iam::${AWS::AccountId}:role/*"},
         "deploy_role_passes_only_its_own_roles"),
    ]
    for sid, field, value, rule in cases:
        bad = copy.deepcopy(template)
        bad["Resources"]["CloudFormationServiceRole"]["Properties"]["Policies"][0]["PolicyDocument"]["Statement"][index[sid]][field] = value
        assert any(rule in f for f in _run(tmp_path, name, bad)), (sid, field)


@needs_guard
def test_use_case_guard_refuses_a_runtime_audience_check_cognito_access_tokens_cannot_pass(tmp_path):
    name = "use-case-dedicated-services"
    bad = _template(name)
    authorizer = bad["Resources"]["Runtime"]["Properties"]["AuthorizerConfiguration"]["CustomJWTAuthorizer"]
    authorizer["AllowedAudience"] = ["npconsoleclient"]
    assert any("runtime_requires_a_pool_jwt" in f for f in _run(tmp_path, name, bad))


@needs_guard
def test_use_case_guards_refuse_a_stage_key_a_stage_key_admin_and_a_key_without_rotation(tmp_path):
    """One key per use case: a stage that creates a key, or a stage role that administers one, fails its guard."""
    stage = _template("use-case-dedicated-services")
    stage["Resources"]["StageKey"] = _template("use-case-key")["Resources"]["UseCaseKey"]
    assert any("stages_create_no_key" in f for f in _run(tmp_path, "use-case-dedicated-services", stage))
    role = _template("stage-service-role")
    statements = role["Resources"]["StageServiceRole"]["Properties"]["Policies"][0]["PolicyDocument"]["Statement"]
    (key,) = [item for item in statements if item.get("Sid") == "UseCaseKey"]
    for action, resource in (("kms:CreateKey", {"Ref": "UseCaseKeyArn"}), ("kms:Decrypt", "*")):
        bad = copy.deepcopy(role)
        (item,) = [x for x in bad["Resources"]["StageServiceRole"]["Properties"]["Policies"][0]["PolicyDocument"][
            "Statement"] if x.get("Sid") == "UseCaseKey"]
        item.update(Action=[*key["Action"], action], Resource=resource)
        assert any("stage_uses_only_the_use_case_and_gateway_keys" in f for f in _run(tmp_path, "stage-service-role", bad)), action
    for prop, value in (("EnableKeyRotation", False), ("PendingWindowInDays", 7)):
        bad = _template("use-case-key")
        bad["Resources"]["UseCaseKey"]["Properties"][prop] = value
        assert any("one_rotating_use_case_key" in f for f in _run(tmp_path, "use-case-key", bad)), prop
    assert _run(tmp_path, "use-case-key", _template("use-case-key")) == []


@needs_guard
def test_audit_archive_guard_refuses_no_lock_a_compliance_default_and_a_bypass(tmp_path):
    name = "audit-archive"
    template = _template(name)
    assert _run(tmp_path, name, template) == []
    unlocked = copy.deepcopy(template)
    del unlocked["Resources"]["AuditArchiveBucket"]["Properties"]["ObjectLockEnabled"]
    compliance = copy.deepcopy(template)
    compliance["Parameters"]["ObjectLockMode"]["Default"] = "COMPLIANCE"
    bypass = copy.deepcopy(template)
    bypass["Resources"]["AuditArchiveBucketPolicy"]["Properties"]["PolicyDocument"]["Statement"].pop()
    for bad, rule in ((unlocked, "archive_is_object_locked_at_creation"),
                      (compliance, "archive_is_object_locked_at_creation"),
                      (bypass, "archive_policy_denies_governance_bypass")):
        assert any(rule in f for f in _run(tmp_path, name, bad)), rule


@pytest.mark.finding("F23.2")
@needs_guard
def test_budget_backstop_guard_refuses_automatic_approval_and_a_partial_deny(tmp_path):
    name = "budget-action-backstop"
    template = _template(name)
    assert _run(tmp_path, name, template) == []
    automatic = copy.deepcopy(template)
    automatic["Resources"]["BudgetAction"]["Properties"]["ApprovalModel"] = "AUTOMATIC"
    assert any("budget_actions_need_manual_approval" in f for f in _run(tmp_path, name, automatic))
    partial = copy.deepcopy(template)
    partial["Resources"]["InvokeDenyPolicy"]["Properties"]["PolicyDocument"]["Statement"][0][
        "Action"
    ] = ["bedrock:InvokeModel*"]
    findings = _run(tmp_path, name, partial)
    assert any("the_applied_policy_denies_model_and_agentcore_invoke" in f for f in findings)


@needs_guard
def test_cfn_lint_flags_an_unknown_iam_action(tmp_path):
    role = {
        "Type": "AWS::IAM::Role",
        "Properties": {
            "AssumeRolePolicyDocument": {
                "Version": "2012-10-17",
                "Statement": [
                    {
                        "Effect": "Allow",
                        "Principal": {"Service": "lambda.amazonaws.com"},
                        "Action": "sts:AssumeRole",
                    }
                ],
            },
            "Policies": [
                {
                    "PolicyName": "fixture",
                    "PolicyDocument": {
                        "Version": "2012-10-17",
                        "Statement": [
                            {"Effect": "Allow", "Action": ["s3:GetObjectz"], "Resource": "*"}
                        ],
                    },
                }
            ],
        },
    }
    findings = _run(tmp_path, "fixture", _with({"Role": role}), EMPTY_GUARD)
    assert any("W3037" in finding for finding in findings), findings


@pytest.mark.finding("F23.1")
def test_template_without_its_own_guard_fails(tmp_path):
    (tmp_path / "guard").mkdir()
    path = tmp_path / "unguarded.yaml"
    path.write_text(json.dumps(MINIMAL))
    assert check.check_template(path, tmp_path / "guard", "cfn-guard") == [
        "no guard file unguarded.guard"
    ]


@pytest.mark.finding("K3")
def test_retained_resource_using_an_unretained_key_fails_k3():
    key = {"Type": "AWS::KMS::Key", "DeletionPolicy": "Delete", "UpdateReplacePolicy": "Delete"}
    log = {
        "Type": "AWS::Logs::LogGroup",
        "DeletionPolicy": {"Ref": "DataDeletionPolicy"},
        "Properties": {"KmsKeyId": {"Fn::GetAtt": ["Key", "Arn"]}},
    }
    secret = {
        "Type": "AWS::SecretsManager::Secret",
        "DeletionPolicy": "Retain",
        "Properties": {"KmsKeyId": {"Fn::Sub": "${Key.Arn}"}},
    }
    findings = check.retained_key_findings(
        {"Resources": {"Key": key, "Log": log, "Secret": secret}}
    )
    assert findings == [
        "K3: retained Log uses Key, which is not retained",
        "K3: retained Secret uses Key, which is not retained",
    ]
    key.update(DeletionPolicy="Retain", UpdateReplacePolicy="Retain")
    assert check.retained_key_findings({"Resources": {"Key": key, "Log": log}}) == []
    # A resource that is deleted with the stack may use any key.
    assert (
        check.retained_key_findings(
            {
                "Resources": {
                    "Key": {**key, "DeletionPolicy": "Delete"},
                    "Log": {**log, "DeletionPolicy": "Delete"},
                }
            }
        )
        == []
    )


def test_published_lambda_version_must_be_retained_and_deleted_with_its_function_l1():
    function = {"Type": "AWS::Lambda::Function"}
    version = {"Type": "AWS::Lambda::Version", "Properties": {"FunctionName": {"Ref": "Function"}}}
    template = {"Resources": {"Function": function, "Version": version},
                "Outputs": {"Arn": {"Value": {"Ref": "Version"}}}}
    assert check.pinned_version_findings(template) == [
        "L1: Version is a published pinned version; it needs DeletionPolicy and UpdateReplacePolicy Retain"
    ]
    version.update(DeletionPolicy="Retain", UpdateReplacePolicy="Retain")
    assert check.pinned_version_findings(template) == []
    function["DeletionPolicy"] = "Retain"  # teardown would leave the function and every version behind
    assert check.pinned_version_findings(template) == [
        "L1: Version must name (Ref) a function of this template that the stack deletes, so teardown removes "
        "its retained versions"
    ]


@pytest.mark.parametrize(
    ("resource", "kind"),
    [({"Type": kind}, kind) for kind in sorted(check.ASYNC_HOP_TYPES)]
    + [
        (
            {"Type": "AWS::Serverless::Function", "Properties": {"Events": {"E": {"Type": "SQS"}}}},
            "SQS",
        )
    ],
)
def test_each_async_hop_without_a_reason_fails_g4(resource, kind):
    hops = check.async_hops({"Resources": {"Hop": resource}})
    assert len(hops) == 1
    findings = check.async_hop_findings({"t.yaml": hops}, [])
    assert findings and "no reason: entry" in findings[0] and kind in findings[0]
    name = next(iter(hops))[0]
    entry = {"template": "t.yaml", "resource": name, "type": kind, "reason": ""}
    assert any("has no reason" in f for f in check.async_hop_findings({"t.yaml": hops}, [entry]))
    entry["reason"] = "fixture"
    assert check.async_hop_findings({"t.yaml": hops}, [entry]) == []
    assert any(
        "no longer exists" in f for f in check.async_hop_findings({"t.yaml": set()}, [entry])
    )


def test_committed_async_hops_match_the_templates():
    entries = check.yaml.safe_load((check.INFRA / "async-hops.yaml").read_text())["hops"]
    found = {}
    for template in sorted((check.INFRA / "templates").glob("*.yaml")):
        parsed, _ = decode(str(template))
        found[template.name] = check.async_hops(parsed)
    assert check.async_hop_findings(found, entries) == []



# CloudFormation's Rules block accepts only these functions; anything else fails at CreateChangeSet.
RULE_FUNCTIONS = {"Fn::And", "Fn::Contains", "Fn::EachMemberEquals", "Fn::EachMemberIn", "Fn::Equals",
                  "Fn::Not", "Fn::Or", "Fn::RefAll", "Fn::ValueOf", "Fn::ValueOfAll", "Ref"}


def _functions(node):
    if isinstance(node, dict):
        for key, value in node.items():
            if key == "Ref" or key.startswith("Fn::"):
                yield key
            yield from _functions(value)
    elif isinstance(node, list):
        for item in node:
            yield from _functions(item)


def test_template_rules_use_only_functions_cloudformation_allows_there():
    bad = {}
    for template in sorted((check.INFRA / "templates").glob("*.yaml")):
        parsed, _ = decode(str(template))
        used = set(_functions((parsed or {}).get("Rules", {}))) - RULE_FUNCTIONS
        if used:
            bad[template.name] = sorted(used)
    assert bad == {}

RULES = check.yaml.safe_load((check.INFRA / "create-time-only.yaml").read_text())


def _change(kind, *, replacement="False", prop=None, action="Modify"):
    details = [{"Target": {"Attribute": "Properties", "Name": prop}}] if prop else []
    return {
        "ResourceChange": {
            "Action": action,
            "LogicalResourceId": "R",
            "ResourceType": kind,
            "Replacement": replacement,
            "Details": details,
        }
    }


@pytest.mark.finding("F1.2")
def test_change_set_refuses_create_time_only_changes_and_protected_replacements():
    assert check.change_set_findings(
        {"Changes": [_change("AWS::KMS::Key", prop="KeySpec")]}, RULES
    ) == ["F1.2: R (AWS::KMS::Key) changes create-time-only KeySpec"]
    for kind in ("AWS::Cognito::UserPoolClient", "AWS::KMS::Key", "AWS::DynamoDB::Table"):
        for replacement in ("True", "Conditional"):
            findings = check.change_set_findings(
                {"Changes": [_change(kind, replacement=replacement)]}, RULES
            )
            assert findings == [f"F1.2: R ({kind}) would be replaced ({replacement})"]


def test_metadata_only_retain_change_and_other_resources_pass():
    # Adding Retain to an existing key shows Modify with Replacement False and no property target.
    assert check.change_set_findings({"Changes": [_change("AWS::KMS::Key")]}, RULES) == []
    assert (
        check.change_set_findings(
            {"Changes": [_change("AWS::Lambda::Function", replacement="True")]}, RULES
        )
        == []
    )
    assert (
        check.change_set_findings(
            {"Changes": [_change("AWS::KMS::Key", prop="Description")]}, RULES
        )
        == []
    )
    assert (
        check.change_set_findings(
            {"Changes": [_change("AWS::KMS::Key", action="Add", prop="KeySpec")]}, RULES
        )
        == []
    )


def test_template_key_changes_with_the_template_each_guard_and_the_guard_version(tmp_path):
    guards = tmp_path / "guard"
    guards.mkdir()
    template = tmp_path / "t.yaml"
    files = {template: "a", guards / check.COMMON_GUARD: "b", guards / "t.guard": "c"}
    for path, text in files.items():
        path.write_text(text)
    keys = {check.template_key(template, guards, "v1"), check.template_key(template, guards, "v2")}
    for path in files:
        path.write_text(path.read_text() + " changed")
        keys.add(check.template_key(template, guards, "v1"))

    assert len(keys) == 5


@needs_guard
def test_a_passed_template_is_checked_again_only_when_an_input_changes(tmp_path, monkeypatch):
    templates, guards = tmp_path / "templates", tmp_path / "guard"
    templates.mkdir()
    guards.mkdir()
    (templates / "t.yaml").write_text(json.dumps(MINIMAL))
    (guards / check.COMMON_GUARD).write_text(EMPTY_GUARD)
    (guards / "t.guard").write_text(EMPTY_GUARD)
    (tmp_path / "hops.yaml").write_text("hops: []\n")
    checked = []
    verdicts = {"t.yaml": [[], ["finding"], [], ["finding"]]}

    def fake_check(template, guard_dir, binary):
        checked.append(template.name)
        return verdicts[template.name].pop(0)

    monkeypatch.setattr(check, "check_template", fake_check)
    argv = ["--templates", str(templates), "--guards", str(guards)]
    argv += ["--async-hops", str(tmp_path / "hops.yaml"), "--cache", str(tmp_path / "cache.json")]

    assert check.main(argv) == 0 and check.main(argv) == 0  # the second run uses the cache
    assert checked == ["t.yaml"]
    (guards / "t.guard").write_text(EMPTY_GUARD + "\n")
    assert check.main(argv) == 1  # changed guard: checked again, and a failure is not cached
    assert check.main(argv) == 0
    assert check.main([*argv, "--no-cache"]) == 1
    assert len(checked) == 4


def test_every_console_function_sets_oidc_auth_mode_a1():
    for template in sorted((check.INFRA / "templates").glob("*.yaml")):
        parsed, errors = decode(str(template))
        assert not errors and check.console_auth_mode_findings(parsed) == [], template.name
    worker = {"Type": "AWS::Serverless::Function",
              "Properties": {"Handler": "aigp_console_api.providers.aws.reference.handler",
                             "Environment": {"Variables": {"AIGP_CONSOLE_AUTH_MODE": "development"}}}}
    assert check.console_auth_mode_findings({"Resources": {"Worker": worker}}) == [
        "A1: Worker packages aigp_console_api; it needs AIGP_CONSOLE_AUTH_MODE: oidc"]
