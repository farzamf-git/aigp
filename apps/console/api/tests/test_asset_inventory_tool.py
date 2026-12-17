"""Ownership reconciliation must reject stale identity and preserve foreign tags."""
import importlib.util
import json
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[4]
spec = importlib.util.spec_from_file_location("asset_inventory_tool", ROOT / "apps/console/infra/tools/asset_inventory.py")
tool = importlib.util.module_from_spec(spec)
spec.loader.exec_module(tool)
ACCOUNT = "123456789012"
STACK = f"arn:aws:cloudformation:us-west-2:{ACCOUNT}:stack/owned/id"


def test_configuration_rejects_another_account_and_reserved_ownership_tags(tmp_path):
    path = tmp_path / "configuration.json"
    value = {"account": ACCOUNT, "stacks": [{"region": "us-west-2",
        "stack_id": STACK.replace(ACCOUNT, "000000000000"), "tags": {"project": "AIGP"}}]}
    path.write_text(json.dumps(value))
    with pytest.raises(ValueError, match="account/region"):
        tool.load_configuration(path)
    value["stacks"][0]["stack_id"] = STACK
    value["stacks"][0]["tags"] = {"aws:cloudformation:stack-name": "forged"}
    path.write_text(json.dumps(value))
    with pytest.raises(ValueError, match="reserved"):
        tool.load_configuration(path)


def inventory_snapshot():
    return {"stacks": [{"region": "us-west-2", "desired_tags": {"aigp:project": "AIGP"},
        "resources": [{"tagging_status": "supported", "arn": "arn:resource",
                      "target": ("lambda", "arn:resource", {}),
                      "tags": {"other-owner": "preserve", "aws:system": "unchanged"}}]}]}


def test_stale_inventory_review_cannot_write_any_tags(tmp_path):
    inventory = object.__new__(tool.Inventory)
    inventory.snapshot = lambda configuration: {"stacks": []}
    inventory.add_tags = lambda *args: pytest.fail("Stale review wrote tags")
    with pytest.raises(ValueError, match="changed"):
        inventory.apply(inventory_snapshot(), {}, tmp_path)
    assert list(tmp_path.iterdir()) == []


def test_additive_reconciliation_preserves_other_owner_and_system_tags(tmp_path):
    inventory = object.__new__(tool.Inventory)
    snapshot = inventory_snapshot()
    native = dict(snapshot["stacks"][0]["resources"][0]["tags"])
    inventory.snapshot = lambda configuration: snapshot
    inventory.read_tags = lambda *args: dict(native)
    calls = []

    def add_tags(target, region, changes):
        calls.append(changes)
        native.update(changes)

    inventory.add_tags = add_tags
    result = inventory.apply(snapshot, {}, tmp_path)
    assert calls == [{"aigp:project": "AIGP"}]
    assert native == {"other-owner": "preserve", "aws:system": "unchanged", "aigp:project": "AIGP"}
    assert result["mutated_resources"] == 1
    assert json.loads((tmp_path / "verified-001.json").read_text())["state"] == "verified"


def test_unknown_native_resource_type_cannot_be_silently_skipped():
    inventory = object.__new__(tool.Inventory)
    inventory.account = ACCOUNT
    with pytest.raises(ValueError, match="coverage"):
        inventory.tag_target({"ResourceType": "AWS::Unknown::NewService", "PhysicalResourceId": "new"},
                             "us-west-2", [])
