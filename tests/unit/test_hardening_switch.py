"""production/switch.sh writes a local Console env that starts (plan WP BLD-3)."""

from __future__ import annotations

import os
import shutil
import subprocess
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
FACTORY = "aigp_console_api.providers.aws.platform_onboarding:configure"
REFERENCE = {
    "AIGP_CONSOLE_MANIFEST_BUCKET": "demo-manifests",
    "AIGP_CONSOLE_ONBOARDING_CONFIGURATION_BUCKET": "demo-manifests",
    "AIGP_CONSOLE_ONBOARDING_CONFIGURATION_KEY": "approved-platform/onboarding/" + "a" * 64 + ".json",
    "AIGP_CONSOLE_ONBOARDING_CONFIGURATION_VERSION": "v1",
    "AIGP_CONSOLE_ONBOARDING_CONFIGURATION_SHA256": "a" * 64,
}


def generated_env(tmp_path, mode, extra=None):
    (tmp_path / "production").mkdir()
    (tmp_path / "apps/console/infra/templates").mkdir(parents=True)
    for name in ("switch.sh", "hardening.toml"):
        shutil.copy(ROOT / "production" / name, tmp_path / "production" / name)
    subprocess.run(["git", "init", "-q"], cwd=tmp_path, check=True)
    env = {key: value for key, value in os.environ.items() if not key.startswith("AIGP_CONSOLE_")}
    subprocess.run(["bash", "production/switch.sh", mode], cwd=tmp_path, check=True, capture_output=True,
                   env={**env, **(extra or {})})
    text = (tmp_path / "production/generated/console.env").read_text()
    return dict(line.split("=", 1) for line in text.splitlines() if line)


def test_without_a_configuration_reference_the_local_env_leaves_the_factory_unset(tmp_path):
    values = generated_env(tmp_path, "demo")
    assert "AIGP_CONSOLE_ONBOARDING_FACTORY" not in values
    assert "AIGP_CONSOLE_DEMO_SIGNING_KEY" not in values
    assert values["AIGP_HARDENING_MODE"] == "demo"


def test_with_a_configuration_reference_the_local_env_sets_the_factory_and_reference(tmp_path):
    values = generated_env(tmp_path, "demo", REFERENCE)
    assert values["AIGP_CONSOLE_ONBOARDING_FACTORY"] == FACTORY
    assert {name: values[name] for name in REFERENCE} == REFERENCE
