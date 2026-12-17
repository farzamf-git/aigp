"""The use-case binding (T8.12): one Control-owned template composed from the existing templates, its values from the
record, and its plan refusals. Hermetic: no AWS calls."""
from __future__ import annotations

import importlib.util
import runpy
import sys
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


binding = _module("binding_use_case_binding", TOOLS / "use_case_binding.py")
use_cases = _module("binding_use_cases", TOOLS / "use_cases.py")
render = _module("binding_iam_render", TOOLS / "iam_render.py")
CONFIG = runpy.run_path(str(ROOT / "apps/console/infra/tools/environments.py"))["load"]("np")
KEY = "arn:aws:kms:ap-southeast-2:111122223333:key/11111111-2222-3333-4444-555555555555"
PLATFORM = {"PrimaryModelId": "us.anthropic.primary-v1", "FallbackModelId": "us.anthropic.fallback-v1",
            "PermissionsBoundaryArn": "arn:aws:iam::111122223333:policy/aigp-np-boundary",
            "NpGatewayKeyArn": KEY, "ConsoleKeyArn": KEY, "UserPoolId": "ap-southeast-2_Abc123",
            "ResourceServerIdentifier": "aigp-np", "MonthlyLimitUsd": "7", "ActionThresholdPercent": "9",
            "ApproverEmail": "owner@example.com"}


@pytest.fixture(scope="module")
def body():
    return binding.template()


def _record(use_case_id: str):
    probe = next(item for item in use_cases.records(CONFIG) if item.id == "probe")
    return probe if use_case_id == "probe" else probe.model_copy(update={
        "id": use_case_id, "use_case_ref": f"use-case:{use_case_id}", "application_ref": f"application:{use_case_id}"})


def _values(body, use_case_id: str, **platform):
    prefixes = {"dev": use_case_id.replace("-", ""), "test": f"{use_case_id.replace('-', '')}test",
                "prod": f"{use_case_id.replace('-', '')}prod"}
    return binding.parameters(_record(use_case_id), environment="np", prefixes=prefixes,
                              budget_roles=[f"{prefix}-runtime-role" for prefix in prefixes.values()],
                              platform={**PLATFORM, **platform}, body=body)


def test_one_template_creates_every_per_use_case_resource(body):
    kinds = sorted(item["Type"] for item in body["Resources"].values())
    assert kinds.count("AWS::KMS::Key") == 1  # one key per use case, no other
    assert kinds.count("AWS::Cognito::UserPoolClient") == 1
    assert {"AWS::ECR::Repository", "AWS::Bedrock::ApplicationInferenceProfile", "AWS::DynamoDB::Table",
            "AWS::BedrockAgentCore::OAuth2CredentialProvider", "AWS::Budgets::Budget",
            "AWS::Budgets::BudgetsAction"} <= set(kinds)
    roles = {name: item for name, item in body["Resources"].items() if name.endswith("StageServiceRole")}
    assert sorted(roles) == ["DevStageServiceRole", "ProdStageServiceRole", "TestStageServiceRole"]
    for name, role in roles.items():  # named aigp-np-stage-<id>-<stage>, boundary on, catalog-rendered policy
        assert role["Properties"]["RoleName"] == {"Ref": name.removesuffix("StageServiceRole") + "StageRoleName"}
        assert role["Properties"]["PermissionsBoundary"] == {"Ref": "PermissionsBoundaryArn"}
        assert role["Properties"]["Policies"][0]["PolicyDocument"]["Statement"]
    assert "Aigp::" not in str(body["Resources"])


def test_the_machine_client_is_client_credentials_invoke_and_five_minutes(body):
    client = body["Resources"]["AgentAgentMachineClient"]["Properties"]
    assert client["AllowedOAuthFlows"] == ["client_credentials"] and client["AccessTokenValidity"] == 5
    assert client["AllowedOAuthScopes"] == [{"Fn::Sub": "${ResourceServerIdentifier}/invoke"}]
    provider = body["Resources"]["AgentAgentGatewayCredentialProvider"]["Properties"]
    secret = provider["Oauth2ProviderConfigInput"]["CustomOauth2ProviderConfig"]["ClientSecret"]
    assert secret == {"Fn::GetAtt": ["AgentAgentMachineClient", "ClientSecret"]}  # straight from Cognito


def test_a_second_use_case_renders_with_no_platform_change(body):
    second = _values(body, "uc2")
    assert second["DevStageRoleName"] == "aigp-np-stage-uc2-dev" and second["UseCaseRef"] == "use-case:uc2"
    assert set(second) == set(_values(body, "probe"))  # the same template, only the record's values differ


def test_a_parameter_outside_its_pattern_is_refused(body):
    with pytest.raises(binding.BindingRefused, match="ApproverEmail"):
        _values(body, "uc2", ApproverEmail="not-an-address")
    with pytest.raises(binding.BindingRefused, match="stages"):
        binding.parameters(_record("uc2"), environment="np", prefixes={"dev": "uctwo"}, budget_roles=[],
                           platform=PLATFORM, body=body)


def test_every_binding_parameter_has_a_pattern_or_bounds(body):
    loose = [name for name, item in body["Parameters"].items()
             if not ({"AllowedPattern", "AllowedValues"} & set(item) or item["Type"] == "Number" and "MinValue" in item)]
    assert not loose


def _change(logical, kind, action, replacement="False"):
    return {"ResourceChange": {"LogicalResourceId": logical, "ResourceType": kind, "Action": action,
                               "Replacement": replacement, "Details": []}}


def test_a_create_plan_is_add_only_and_a_client_change_is_refused(body):
    create = [_change(name, item["Type"], "Add") for name, item in body["Resources"].items()]
    assert binding.plan_refusals(create) == []
    refused = binding.plan_refusals([_change("AgentAgentMachineClient", "AWS::Cognito::UserPoolClient", "Modify"),
                                     _change("KeyUseCaseKey", "AWS::KMS::Key", "Modify", "True"),
                                     _change("ClientBudgetLedger", "AWS::DynamoDB::Table", "Remove")])
    assert any("add-only" in item for item in refused)
    assert any("KeyUseCaseKey" in item and "replaced" in item for item in refused)
    assert any("ClientBudgetLedger would be removed" in item for item in refused)


def test_an_include_refuses_an_unknown_parameter():
    composed = {"Resources": {"Key": {"Aigp::Include": {"Template": "use-case-key.yaml",
                                                        "Parameters": {"Nope": "x"}}}}}
    with pytest.raises(render.RenderError, match="Nope"):
        render.compose(composed, load=lambda path: yaml.load(path.read_text(encoding="utf-8"),
                                                             Loader=binding._host().CfnLoader), folder=render.TEMPLATES)
