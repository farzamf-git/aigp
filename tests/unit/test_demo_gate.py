import importlib.util
import re
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[2]
SPEC = importlib.util.spec_from_file_location("aigp_local_ci_hardening", ROOT / "tools/local_ci.py")
ci = importlib.util.module_from_spec(SPEC)
sys.modules[SPEC.name] = ci
SPEC.loader.exec_module(ci)
HARDENING = (ROOT / "production/hardening.toml").read_text(encoding="utf-8")
DEMO_SKIPS = {"release-receipts", "sdk-build", "detached-signature-verifier", "browser-desktop-and-narrow"}


@pytest.fixture(autouse=True)
def no_override(monkeypatch):
    monkeypatch.delenv("AIGP_FULL_TESTS", raising=False)


def plan_for(tmp_path, mode):
    (tmp_path / "production").mkdir()
    (tmp_path / "production/hardening.toml").write_text(
        re.sub(r'(?m)^mode = "[a-z]+"$', f'mode = "{mode}"', HARDENING), encoding="utf-8"
    )
    return {step.name: step for step in ci.validation_plan(tmp_path, tmp_path / "out")}


def test_demo_profile_drops_only_its_listed_steps_and_their_edges(tmp_path):
    plan = plan_for(tmp_path, "demo")
    assert not DEMO_SKIPS & plan.keys()
    assert {"secret-scan", "lint", "sdk-tests", "api-and-architecture", "web-build"} <= plan.keys()
    assert all(set(step.requires) <= plan.keys() for step in plan.values())


def test_production_profile_keeps_every_step(tmp_path):
    assert DEMO_SKIPS <= plan_for(tmp_path, "production").keys()


def test_unknown_mode_fails_closed(tmp_path):
    with pytest.raises(KeyError):
        plan_for(tmp_path, "relaxed")
