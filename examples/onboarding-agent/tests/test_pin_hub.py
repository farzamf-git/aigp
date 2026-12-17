"""tools/pin_hub.py: the hub pin is one value the user sets (control_bundle_ref and approved_bundle_version)."""

from __future__ import annotations

import importlib.util
import shutil
from pathlib import Path

import pytest
import yaml

spec = importlib.util.spec_from_file_location("pin_hub", Path(__file__).parents[1] / "tools" / "pin_hub.py")
tool = importlib.util.module_from_spec(spec)
spec.loader.exec_module(tool)


@pytest.fixture
def manifest(tmp_path):
    path = tmp_path / "manifest.yaml"
    shutil.copyfile(tool.KIT_MANIFEST, path)
    return path


def test_pin_sets_both_lines_and_keeps_the_rest(manifest):
    # The rest, with np's environment names derived for dev1 (tests/test_kit_environment.py checks every name).
    before = yaml.safe_load(manifest.read_text().replace("/aigp/np/", "/aigp/dev1/").replace("aigp-np-", "aigp-dev1-"))
    tool.pin("hub:dev1@1", manifest)
    after = yaml.safe_load(manifest.read_text())
    assert (after["control_bundle_ref"], after["approved_bundle_version"]) == ("hub:dev1@1", 1)
    assert {k: v for k, v in after.items() if k not in {"control_bundle_ref", "approved_bundle_version"}} == {
        k: v for k, v in before.items() if k not in {"control_bundle_ref", "approved_bundle_version"}}


@pytest.mark.parametrize("ref", ["hub:np", "hub:np@0", "hub:Dev-1@1", "np@3", "hub:dev1@1 extra"])
def test_a_malformed_reference_is_refused_before_any_write(manifest, ref):
    before = manifest.read_text()
    with pytest.raises(ValueError, match="hub head reference"):
        tool.pin(ref, manifest)
    assert manifest.read_text() == before
