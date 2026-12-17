"""host.py turns production/hardening.toml into plain CloudFormation parameters."""
import importlib.util
import re
from pathlib import Path

import pytest
import yaml

ROOT = Path(__file__).resolve().parents[4]
spec = importlib.util.spec_from_file_location("hardening_host", ROOT / "apps/console/infra/tools/host.py")
hosting = importlib.util.module_from_spec(spec)
spec.loader.exec_module(hosting)
CONSOLE = yaml.load((ROOT / "apps/console/infra/templates/console.yaml").read_text(), Loader=hosting.CfnLoader)


def committed_with_mode(tmp_path, mode):
    """Copy the committed hardening.toml with its mode replaced."""
    text = (ROOT / "production/hardening.toml").read_text()
    path = tmp_path / "hardening.toml"
    path.write_text(re.sub(r'(?m)^mode = ".*"$', f'mode = "{mode}"', text, count=1))
    return path


@pytest.mark.parametrize("mode", ["production", "demo"])
def test_committed_profiles_map_onto_allowed_console_parameters(tmp_path, mode):
    values = hosting.hardening_parameters(CONSOLE, committed_with_mode(tmp_path, mode))
    assert set(values) == {"DataDeletionPolicy", "NamedDataDeletionPolicy", "PointInTimeRecovery", "BucketVersioning", "LogRetentionDays",
                           "HardeningMode", "ApprovalIssuer"}  # T10.4: AigpAgentsEvaluations is read from the hub head
    assert values["HardeningMode"] == mode
    assert "PolicyEngineMode" not in values  # one owner with the Gateway: the edition (Hosting.console_edition), 14 Nov
    assert "GuardrailsDefault" not in values  # T10.4: the hub head's switch owns it (the edition seeds it once)
    for name, value in values.items():
        allowed = CONSOLE["Parameters"][name].get("AllowedValues")
        assert allowed is None or value in [str(item) for item in allowed]


def test_both_profiles_set_one_onboarding_factory_and_differ_only_by_approval_issuer():
    # Plan WP BLD-3: the platform factory in both profiles; the demo HMAC verifier is not selected.
    import tomllib
    profiles = tomllib.loads((ROOT / "production/hardening.toml").read_text())["profiles"]
    demo, production = profiles["demo"]["console"], profiles["production"]["console"]
    assert demo["AIGP_CONSOLE_ONBOARDING_FACTORY"] == production["AIGP_CONSOLE_ONBOARDING_FACTORY"] \
        == "aigp_console_api.providers.aws.platform_onboarding:configure"
    assert {name for name in demo if demo[name] != production.get(name)} == {"AIGP_CONSOLE_APPROVAL_ISSUER"}


def test_committed_production_profile_equals_the_template_defaults(tmp_path):
    values = hosting.hardening_parameters(CONSOLE, committed_with_mode(tmp_path, "production"))
    assert values == {name: str(CONSOLE["Parameters"][name]["Default"]) for name in values}


def test_only_declared_parameters_are_returned(tmp_path):
    path = tmp_path / "hardening.toml"
    path.write_text('mode = "demo"\n[profiles.demo.infra]\nDataDeletionPolicy = "Delete"\n'
                    'LogRetentionDays = "7"\n[profiles.demo.console]\n')
    template = {"Parameters": {"LogRetentionDays": {"Type": "Number", "Default": 30}}}
    assert hosting.hardening_parameters(template, path) == {"LogRetentionDays": "7"}


def test_missing_file_keeps_template_defaults(tmp_path):
    assert hosting.hardening_parameters(CONSOLE, tmp_path / "absent.toml") == {}


@pytest.mark.parametrize("text", [
    'mode = "staging"\n[profiles.demo.infra]\n[profiles.demo.console]\n',
    'mode = "demo"\n[profiles.demo.console]\n',
    '[profiles.production.infra]\n[profiles.production.console]\n',
])
def test_unknown_mode_or_incomplete_profile_fails_closed(tmp_path, text):
    path = tmp_path / "hardening.toml"
    path.write_text(text)
    with pytest.raises(ValueError, match="no complete profile"):
        hosting.hardening_parameters(CONSOLE, path)


def test_existing_protected_stack_cannot_be_lowered_but_new_stacks_can():
    stack = {"Parameters": [{"ParameterKey": "DataDeletionPolicy", "ParameterValue": "Retain"},
                            {"ParameterKey": "PointInTimeRecovery", "ParameterValue": "true"}]}
    with pytest.raises(ValueError, match="DataDeletionPolicy, PointInTimeRecovery"):
        hosting.refuse_protection_downgrade(stack, {"DataDeletionPolicy": "Delete", "PointInTimeRecovery": "false"})
    hosting.refuse_protection_downgrade(stack, {"DataDeletionPolicy": "Retain"})
    hosting.refuse_protection_downgrade(None, {"DataDeletionPolicy": "Delete"})
    hosting.refuse_protection_downgrade({"Parameters": [{"ParameterKey": "DataDeletionPolicy", "ParameterValue": "Delete"}]},
                                     {"DataDeletionPolicy": "Retain"})
