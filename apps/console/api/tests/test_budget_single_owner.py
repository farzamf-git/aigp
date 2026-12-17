"""Control owns every budget amount (owner decision 2026-11-11): the hub catalog files are the only place one lives.

The Execution plane (Gateway interceptors) enforces the amounts it reads from the enforced Control bundle; the
approved configuration, np.toml, the templates and the tools never hold one.
"""

from __future__ import annotations

import importlib.util
import json
import re
import tomllib
from pathlib import Path

import yaml

ROOT = Path(__file__).resolve().parents[4]
CONFIG = ROOT / "apps/console/infra/config"
HUB_FILE = re.compile(r"^[a-z][a-z0-9]{1,7}-hub-v[0-9]+\.json$")  # <environment>-hub-v<N>.json
AMOUNT_KEY = re.compile(r"(?i)(budget|limit_?usd|amount_?usd|single_request_limit|threshold_?percent)")
NUMBER = re.compile(r"^(value:)?\s*[0-9]+(\.[0-9]+)?\s*$")
# A quoted decimal or a float literal given to a budget-named Python name.
PYTHON_AMOUNT = re.compile(
    r"(?i)(budget|limit_usd|amount_usd|single_request_limit)\w*\"?\s*[=:]\s*(Decimal\()?(\"[0-9.]+\"|'[0-9.]+'|[0-9]+\.[0-9]+)")


def _amount_keys(value, path=()):
    if isinstance(value, dict):
        for key, item in value.items():
            if AMOUNT_KEY.search(key):
                yield "/".join((*path, key))
            yield from _amount_keys(item, (*path, key))
    elif isinstance(value, list):
        for index, item in enumerate(value):
            yield from _amount_keys(item, (*path, str(index)))


def _numeric_amounts(value, path=()):
    if isinstance(value, dict):
        for key, item in value.items():
            if AMOUNT_KEY.search(key) and (isinstance(item, int | float) or NUMBER.match(str(item))):
                yield "/".join((*path, key))
            yield from _numeric_amounts(item, (*path, key))


def test_the_approved_configuration_holds_no_budget():
    for path in CONFIG.glob("*.json"):
        if HUB_FILE.match(path.name):
            continue
        assert list(_amount_keys(json.loads(path.read_text(encoding="utf-8")))) == [], path.name


def test_np_toml_holds_no_budget_amount_and_the_backstop_reads_the_hub():
    config = tomllib.loads((CONFIG / "np.toml").read_text(encoding="utf-8"))
    assert list(_numeric_amounts(config)) == []
    sources = config["stack_steps"]["np-budget-backstop"]["inputs_from"]
    assert {sources[key].split(":", 1)[0] for key in ("MonthlyLimitUsd", "ActionThresholdPercent")} == {"hub"}


def test_templates_take_every_budget_amount_as_an_input():
    spec = importlib.util.spec_from_file_location("budget_owner_host", ROOT / "apps/console/infra/tools/host.py")
    host = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(host)
    for path in (ROOT / "apps/console/infra/templates").glob("*.yaml"):
        template = yaml.load(path.read_text(encoding="utf-8"), Loader=host.CfnLoader) or {}
        for name, parameter in (template.get("Parameters") or {}).items():
            assert not (AMOUNT_KEY.search(name) and "Default" in parameter), f"{path.name}: {name} has a Default"
        for name, resource in (template.get("Resources") or {}).items():
            if resource.get("Type") == "AWS::Budgets::Budget":
                amount = resource["Properties"]["Budget"]["BudgetLimit"]["Amount"]
                assert isinstance(amount, dict), f"{path.name}: {name} has a literal budget amount"


def test_tools_hold_no_budget_amount():
    for path in (*(ROOT / "apps/console/infra/tools").glob("*.py"), *(ROOT / "tools").glob("*.py")):
        found = [line for line in path.read_text(encoding="utf-8").splitlines() if PYTHON_AMOUNT.search(line)]
        assert found == [], path.name


def test_the_gate_catches_an_amount_in_each_place():
    """The checks above are not vacuous: each place's form of a budget amount is found."""
    assert list(_amount_keys({"client": {"budget_policy": {"single_request_limit": "0.05"}}}))
    assert list(_numeric_amounts({"np_acceptance": {"tiny_budget_usd": "0.000001"}}))
    assert list(_numeric_amounts({"inputs_from": {"MonthlyLimitUsd": "value:200"}}))
    assert PYTHON_AMOUNT.search('TINY_BUDGET_USD = Decimal("0.000001")')
    assert PYTHON_AMOUNT.search('"single_request_limit": "1.00"')
