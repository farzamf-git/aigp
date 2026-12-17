"""The kit's environment is one value: the environment in the hub pin (tools/pin_hub.py), never a literal np.

The np invariant (like agentic-harness apps/console/api/tests/test_environments.py): np renders exactly as before the
environment became a value. The fixture holds the sha256 of every kit digest input (the manifest and the templates
it lists) and of the source-bucket template as host.py plans it for np, taken before the change; equal digests mean
np's kit digest and its existing records stay valid. An intended np change regenerates the fixture
(``python tests/test_kit_environment.py``) in the same review.
"""

from __future__ import annotations

import hashlib
import importlib.util
import json
import re
import shutil
from pathlib import Path

import yaml
from agentic_harness_delivery.deployment.hookup_kit import load_template

ROOT = Path(__file__).parents[1]
KIT = ROOT / "kit"
BEFORE = Path(__file__).with_name("fixtures") / "np-kit-before-environment.json"
spec = importlib.util.spec_from_file_location("pin_hub", ROOT / "tools" / "pin_hub.py")
pin_hub = importlib.util.module_from_spec(spec)
spec.loader.exec_module(pin_hub)
NAMES = re.compile(r"/aigp/([a-z][a-z0-9]{1,7})/|\baigp-([a-z][a-z0-9]{1,7})-")


def folded(template: dict, environment: str) -> dict:
    """host.py's plan-time fold (agentic-harness iam_render.fold_environment) for this one template's uses."""
    text = json.dumps({key: value for key, value in template.items() if key != "Parameters"})
    template = json.loads(text.replace("${AigpEnvironmentName}", environment))
    for resource in template["Resources"].values():
        name = resource["Properties"].get("Name")
        if isinstance(name, dict) and set(name) == {"Fn::Sub"} and "${" not in name["Fn::Sub"]:
            resource["Properties"]["Name"] = name["Fn::Sub"]
    return template


def np_rendering(source_bucket: str | None = None) -> dict:
    inputs = ["manifest.yaml", *yaml.safe_load((KIT / "manifest.yaml").read_text())["templates"]]
    bucket = load_template(source_bucket or (KIT / "source-bucket.yaml").read_text(encoding="utf-8"))
    return {"kit_digest_inputs": {item: hashlib.sha256((KIT / item).read_bytes()).hexdigest() for item in inputs},
            "source-bucket.yaml": hashlib.sha256(json.dumps(folded(bucket, "np"), sort_keys=True).encode()).hexdigest()}


def test_np_renders_exactly_as_before():
    assert np_rendering() == json.loads(BEFORE.read_text(encoding="utf-8"))


def test_the_manifest_names_one_environment_the_one_its_hub_pin_names():
    text = (KIT / "manifest.yaml").read_text(encoding="utf-8")
    pinned = yaml.safe_load(text)["control_bundle_ref"].removeprefix("hub:").split("@")[0]
    assert {a or b for a, b in NAMES.findall(text)} == {pinned} == {"np"}


def test_pinning_another_environment_derives_every_name_and_np_round_trips(tmp_path):
    manifest = tmp_path / "manifest.yaml"
    shutil.copyfile(KIT / "manifest.yaml", manifest)
    before = manifest.read_bytes()
    pin_hub.pin("hub:np@74", manifest)
    assert manifest.read_bytes() == before
    pin_hub.pin("hub:dev1@1", manifest)
    text = manifest.read_text(encoding="utf-8")
    assert {a or b for a, b in NAMES.findall(text)} == {"dev1"}
    raw = yaml.safe_load(text)
    assert (raw["runtime_repository"], raw["stack_name"]) == ("aigp-dev1-onboarding-agent", "aigp-dev1-probe-dev")
    for stage in raw["stages"]:
        assert stage["parameters"]["GatewayIdentifier"] == "/aigp/dev1/aigp-dev1-gw-foundation/GatewayId"
        assert stage["parameters"]["SourceBucketName"] == "/aigp/dev1/build/SourceBucketName"
    pin_hub.pin("hub:np@74", manifest)
    assert manifest.read_bytes() == before


def test_the_source_bucket_exports_the_names_the_manifest_reads_for_any_environment():
    template = load_template((KIT / "source-bucket.yaml").read_text(encoding="utf-8"))
    stage = yaml.safe_load((KIT / "manifest.yaml").read_text())["stages"][0]["parameters"]
    for environment in ("np", "dev1"):
        names = {item["Properties"]["Name"] for item in folded(template, environment)["Resources"].values()
                 if item["Type"] == "AWS::SSM::Parameter"}
        assert names == {stage[key].replace("/aigp/np/", f"/aigp/{environment}/")
                         for key in ("SourceBucketName", "SourceBucketKeyArn")}


if __name__ == "__main__":
    BEFORE.write_text(json.dumps(np_rendering(), indent=2, sort_keys=True) + "\n", encoding="utf-8")
