"""T10.2: the universal Guardrail is a Control stack from the hub catalog; its versions (and the kit's) are retained."""

from __future__ import annotations

import importlib.util
import sys
from pathlib import Path

import yaml

from agentic_harness.core.control_catalog import GuardrailDefinition

ROOT = Path(__file__).resolve().parents[4]
spec = importlib.util.spec_from_file_location("t102_host", ROOT / "apps/console/infra/tools/host.py")
host = importlib.util.module_from_spec(spec)
sys.modules[spec.name] = host
spec.loader.exec_module(host)
CONFIG = host.environment_config("np")
STEP = CONFIG["stack_steps"]["np-control-guardrail"]
MATRIX = ROOT / "apps/console/infra/kms-access-matrix/console.ConsoleKey.yaml"
DOC = "https://docs.aws.amazon.com/bedrock/latest/userguide/guardrails-permissions-kms.html"


def test_one_control_stack_step_deploys_the_hub_catalogs_guardrail_on_the_console_key():
    assert STEP["executor"] == "owner" and STEP["template"].endswith("control-guardrail.yaml")
    assert STEP["from_outputs"] == {"ConsoleKeyArn": "aigp-np-console/ConsoleKeyArn"}
    # The hub file owns the strengths: every from_hub path is a GuardrailDefinition field, resolved from the hub.
    values = {key: host.sibling_tool("live_state").hub_value(CONFIG, path) for key, path in STEP["from_hub"].items()}
    definition = GuardrailDefinition.model_validate({path.split(".", 1)[1]: values[key]
                                                     for key, path in STEP["from_hub"].items()})
    template = host.load_step_template(STEP, "np")
    assert not any("Default" in body for body in template["Parameters"].values())  # no second owner
    guardrail = template["Resources"]["Guardrail"]["Properties"]
    assert guardrail["KmsKeyArn"] == {"Ref": "ConsoleKeyArn"}
    assert guardrail["ContentPolicyConfig"]["FiltersConfig"][0] == {
        "Type": "PROMPT_ATTACK", "InputStrength": {"Ref": "GuardrailPromptAttackStrength"}, "OutputStrength": "NONE"}
    assert definition.prompt_attack_input_strength == values["GuardrailPromptAttackStrength"]
    assert "GuardrailVersion" in template["Outputs"]


def test_a_strength_change_plans_a_new_version_and_keeps_the_pinned_one():
    # The Description names the strengths (a change is a replacement); Retain keeps the old version on replace and delete.
    for name in ("control-guardrail.yaml",):
        template = host.load_planned_template(ROOT / "apps/console/infra/templates" / name)
        version = template["Resources"]["GuardrailVersion"]
        assert version["UpdateReplacePolicy"] == version["DeletionPolicy"] == "Retain", name
        assert "${GuardrailPromptAttackStrength}" in version["Properties"]["Description"]["Fn::Sub"], name
    stack = host.load_step_template(STEP, "np")["Resources"]["Guardrail"]
    assert stack["DeletionPolicy"] == "Retain"  # a Guardrail's deletion deletes its versions


def test_the_console_key_rows_cover_the_guardrail_creator_and_the_interceptors_apply_without_a_key_policy_change():
    rows = yaml.safe_load(MATRIX.read_text(encoding="utf-8"))["rows"]
    (creator,) = [row for row in rows if row["principal"] == "OperatorPrincipal"]
    assert set(creator["operations"]) == {"kms:Decrypt", "kms:GenerateDataKey", "kms:DescribeKey", "kms:CreateGrant"}
    for role in ("RequestRole", "ResponseRole"):
        (row,) = [row for row in rows if row["principal"] == role and row.get("role_sid") == "HubGuardrailKey"]
        assert row["operations"] == ["kms:Decrypt"] and row["path_kind"].startswith("iam-policy")
        assert DOC in row["evidence"]
    interceptors = host.load_planned_template(ROOT / "apps/console/infra/templates/shared-interceptors.yaml")
    for role in ("RequestRole", "ResponseRole"):
        statements = [item for policy in interceptors["Resources"][role]["Properties"]["Policies"]
                      for item in policy["PolicyDocument"]["Statement"] if item.get("Sid") == "HubGuardrailKey"]
        assert statements and all(item["Resource"] == {"Ref": "ConsoleKeyArn"} and item["Action"] in (
            "kms:Decrypt", ["kms:Decrypt"]) for item in statements), role
