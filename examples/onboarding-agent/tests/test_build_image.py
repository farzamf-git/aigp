"""tools/build_image.py: arm64 build without a push, and a push only as the live-check role (hermetic)."""

from __future__ import annotations

import base64
import hashlib
import importlib.util
import json
import subprocess
import sys
from pathlib import Path
from types import SimpleNamespace

import pytest

spec = importlib.util.spec_from_file_location("build_image", Path(__file__).parents[1] / "tools" / "build_image.py")
tool = importlib.util.module_from_spec(spec)
sys.modules[spec.name] = tool
spec.loader.exec_module(tool)

URI = "111122223333.dkr.ecr.us-west-2.amazonaws.com/aigp-np-onboarding-agent"
DIGEST = "sha256:" + "ab" * 32


@pytest.fixture
def workspace(tmp_path, monkeypatch):
    monkeypatch.setattr(tool, "RECEIPT", tmp_path / "image.json")
    monkeypatch.setattr(tool, "BUNDLE", tmp_path / "bundle")
    monkeypatch.setattr(tool, "EXPECTATION", tmp_path / "bundle.expected.json")
    (tmp_path / "bundle").mkdir()
    (tmp_path / "bundle.expected.json").write_text(json.dumps({"subject": {"compilation_ref": "hub:np@10"}}))
    monkeypatch.setattr(tool, "KIT_MANIFEST", tmp_path / "manifest.yaml")
    (tmp_path / "manifest.yaml").write_text('control_bundle_ref: "hub:np@10"  # comment\n')
    monkeypatch.setattr(tool, "SDK_CONTEXT", tmp_path / "context" / "sdk-wheels")
    release = tmp_path / "release"  # a downloaded signed release: no agentic-harness checkout anywhere
    (release / "publication").mkdir(parents=True)
    (release / WHEEL).write_bytes(b"signed wheel")
    (release / "aigp_agentic_harness_delivery-0.4.5.dev0-py3-none-any.whl").write_bytes(b"not for the image")
    publish(release, hashlib.sha256(b"signed wheel").hexdigest())
    return tmp_path


WHEEL = "aigp_agentic_harness-0.4.5.dev0-py3-none-any.whl"
REVISION = "ab" * 20


def publish(release, sha256, *, signed=True):
    """release-manifest.json as AIGP publishes it, and its signature file bound by payload_sha256."""
    manifest = json.dumps({"release_version": "0.4.5.dev0", "artifacts": [
        {"distribution": "aigp-agentic-harness", "kind": "wheel", "filename": WHEEL, "sha256": sha256},
        {"distribution": "aigp-agentic-harness", "kind": "sdist", "filename": "aigp_agentic_harness-0.4.5.dev0.tar.gz"},
        {"distribution": "aigp-agentic-harness-delivery", "kind": "wheel", "sha256": "00",
         "filename": "aigp_agentic_harness_delivery-0.4.5.dev0-py3-none-any.whl"}],
        "evidence": {"source_provenance": {"clean": True, "revision": REVISION}}}).encode()
    (release / "publication" / "release-manifest.json").write_bytes(manifest)
    (release / "publication" / "release-manifest.signature.json").write_text(json.dumps(
        {"payload_sha256": hashlib.sha256(manifest if signed else b"other").hexdigest()}))


def runner(architecture="arm64"):
    calls = []

    def run(command, **kwargs):
        calls.append((command, kwargs))
        stdout = f"{architecture} sha256:{'cd' * 32}" if command[1:3] == ["image", "inspect"] else ""
        return subprocess.CompletedProcess(command, 0, stdout, "")
    return run, calls


def test_build_is_arm64_single_manifest_and_never_pushes(workspace):
    run, calls = runner()
    receipt = tool.build(URI, "dev-1", sdk_release=workspace / "release", environment="np", run=run,
                         which=lambda name: f"/bin/{name}")
    assert calls[0][0][:5] == ["docker", "build", "--platform", "linux/arm64", "--provenance=false"]
    assert not any(command[1] in {"push", "login"} for command, _ in calls)
    assert receipt == {"image": f"{URI}:dev-1", "architecture": "arm64", "image_id": "sha256:" + "cd" * 32,
                       "engine": "docker", "pushed": False, "sdk_wheels": [WHEEL],
                       "sdk_release": {"version": "0.4.5.dev0", "revision": REVISION}}
    assert [path.name for path in tool.SDK_CONTEXT.iterdir()] == [WHEEL]


def test_build_stops_before_docker_on_a_tampered_or_missing_sdk_wheel(workspace):
    run, calls = runner()
    publish(workspace / "release", "ff" * 32)
    with pytest.raises(tool.BuildError, match="does not match the release manifest"):
        tool.build(URI, "dev-1", sdk_release=workspace / "release", environment="np", run=run,
                   which=lambda name: "/bin/docker")
    publish(workspace / "release", hashlib.sha256(b"signed wheel").hexdigest(), signed=False)
    with pytest.raises(tool.BuildError, match="signs another manifest"):
        tool.build(URI, "dev-1", sdk_release=workspace / "release", environment="np", run=run,
                   which=lambda name: "/bin/docker")
    publish(workspace / "release", hashlib.sha256(b"signed wheel").hexdigest())
    (workspace / "release" / WHEEL).unlink()
    with pytest.raises(tool.BuildError, match="is missing"):
        tool.build(URI, "dev-1", sdk_release=workspace / "release", environment="np", run=run,
                   which=lambda name: "/bin/docker")
    with pytest.raises(tool.BuildError, match="manifest .* is unreadable"):
        tool.build(URI, "dev-1", sdk_release=workspace / "elsewhere", environment="np", run=run,
                   which=lambda name: "/bin/docker")
    assert calls == []


def test_build_uses_finch_without_docker_and_refuses_a_wrong_architecture_or_a_missing_bundle(workspace):
    run, calls = runner("amd64")
    with pytest.raises(tool.BuildError, match="arm64"):
        tool.build(URI, "dev-1", sdk_release=workspace / "release", environment="np", run=run,
                   which=lambda name: "/bin/finch" if name == "finch" else None)
    assert calls[0][0][:2] == ["finch", "build"] and "--provenance=false" not in calls[0][0]
    with pytest.raises(tool.BuildError, match="neither docker nor finch"):
        tool.engine(lambda name: None)
    (workspace / "bundle.expected.json").unlink()
    with pytest.raises(tool.BuildError, match="signed bundle"):
        tool.build(URI, "dev-1", sdk_release=workspace / "release", environment="np", run=run,
                   which=lambda name: "/bin/docker")


def test_build_refuses_a_bundle_other_than_the_one_the_kit_names(workspace):
    run, calls = runner()
    (workspace / "bundle.expected.json").write_text(json.dumps({"subject": {"compilation_ref": "hub:np@7"}}))
    with pytest.raises(tool.BuildError, match="is hub:np@7, but the kit names hub:np@10"):
        tool.build(URI, "dev-1", sdk_release=workspace / "release", environment="np", run=run,
                   which=lambda name: "/bin/docker")
    (workspace / "bundle.expected.json").write_text("{}")
    with pytest.raises(tool.BuildError, match="names no subject.compilation_ref"):
        tool.build(URI, "dev-1", sdk_release=workspace / "release", environment="np", run=run,
                   which=lambda name: "/bin/docker")
    assert calls == []


@pytest.mark.parametrize("uri", ["111122223333.dkr.ecr.us-west-2.amazonaws.com/onboarding-agent",
                                 "public.ecr.aws/aigp-np-x", URI + ":tag"])
def test_only_aigp_np_ecr_repositories(uri, workspace):
    with pytest.raises(tool.BuildError, match="aigp-np"):
        tool.build(uri, "dev-1", sdk_release=Path("unused"), environment="np", run=runner()[0],
                   which=lambda name: "/bin/docker")


def test_the_repository_and_the_live_check_role_derive_from_the_environment():
    assert tool.parse(URI.replace("aigp-np-", "aigp-dev1-"), "dev-1", "dev1")["name"] == "aigp-dev1-onboarding-agent"
    assert tool.live_check_role("dev1") == "aigp-dev1-live-check"
    with pytest.raises(tool.BuildError, match="aigp-dev1"):
        tool.parse(URI, "dev-1", "dev1")  # np's repository is not dev1's
    for name in ("Dev1", "d", "dev-1", "toolongname", ".*"):
        with pytest.raises(tool.BuildError, match="not an environment name"):
            tool.live_check_role(name)


# A stand-in for agentic-harness apps/console/infra/tools/live_state.py (the same names build_image uses), so this
# test stays hermetic; agentic-harness's batch rehearsal runs this tool against the real register.
STUB_REGISTER = """
import json
from pathlib import Path

class ImageRecord(dict):
    pass

class Register:
    def __init__(self, path):
        self.path = path

    @classmethod
    def for_environment(cls, environment, root):
        return cls(Path(root) / "build" / "live" / environment / "live-state.json")

    def load(self):
        images = json.loads(self.path.read_text()) if self.path.is_file() else {}
        return type("State", (), {"images": {key: type("Image", (), value) for key, value in images.items()}})

    def record(self, collection, key, model, **fields):
        images = json.loads(self.path.read_text()) if self.path.is_file() else {}
        images[key] = {name: str(value) for name, value in fields.items()}
        self.path.parent.mkdir(parents=True, exist_ok=True)
        self.path.write_text(json.dumps(images))
"""


@pytest.fixture
def harness(tmp_path):
    tools = tmp_path / "agentic-harness" / "apps" / "console" / "infra" / "tools"
    tools.mkdir(parents=True)
    (tools / "live_state.py").write_text(STUB_REGISTER)
    return tmp_path / "agentic-harness"


def recorded(harness):
    return json.loads((harness / "build/live/np/live-state.json").read_text())


def session(arn, images):
    token = base64.b64encode(b"AWS:secret-password").decode()
    ecr = SimpleNamespace(get_authorization_token=lambda: {"authorizationData": [{"authorizationToken": token}]},
                          describe_images=lambda repositoryName, imageIds: {"imageDetails": images},
                          describe_repositories=lambda repositoryNames: {"repositories": [{
                              "repositoryArn": "arn:aws:ecr:us-west-2:111122223333:repository/" + repositoryNames[0],
                              "repositoryUri": URI}]})
    clients = {"sts": SimpleNamespace(get_caller_identity=lambda: {"Arn": arn}), "ecr": ecr}
    return SimpleNamespace(client=lambda name, **_: clients[name])


PUSHED_AT = "2026-11-11T09:00:00+00:00"


def test_push_runs_only_as_the_live_check_role_and_records_the_ecr_digest(workspace, harness):
    run, calls = runner()
    with pytest.raises(tool.BuildError, match="aigp-np-live-check"):
        tool.push(URI, "dev-1", session=session("arn:aws:sts::111122223333:assumed-role/Admin/me", []), run=run,
                  which=lambda name: "/bin/docker", environment="np", harness=harness)
    assert calls == []
    with pytest.raises(tool.BuildError, match="live-state register tool"):
        tool.push(URI, "dev-1", session=session("any", []), run=run, environment="np", harness=workspace / "none")
    assert calls == []  # nothing is pushed that the register could not record
    lcr = "arn:aws:sts::111122223333:assumed-role/aigp-np-live-check/batch-1"
    receipt = tool.push(URI, "dev-1", session=session(lcr, [{"imageDigest": DIGEST, "imagePushedAt": PUSHED_AT}]),
                        run=run, which=lambda name: "/bin/docker", environment="np", harness=harness)
    assert recorded(harness)["aigp-np-onboarding-agent:dev-1"] == {
        "repository": "aigp-np-onboarding-agent", "tag": "dev-1", "digest": DIGEST, "pushed_at": PUSHED_AT,
        "repository_arn": "arn:aws:ecr:us-west-2:111122223333:repository/aigp-np-onboarding-agent",
        "repository_uri": URI}
    login, pushed = calls
    assert login[0] == ["docker", "login", "--username", "AWS", "--password-stdin",
                        "111122223333.dkr.ecr.us-west-2.amazonaws.com"]
    assert login[1]["input"] == "secret-password" and "secret-password" not in " ".join(login[0])
    assert pushed[0] == ["docker", "push", f"{URI}:dev-1"]
    assert receipt["image_digest"] == DIGEST and receipt["pushed"] is True
    with pytest.raises(tool.BuildError, match="one digest"):
        tool.push(URI, "dev-1", session=session(lcr, []), run=run, which=lambda name: "/bin/docker",
                  environment="np", harness=harness)


def test_without_a_tag_build_takes_the_next_one_and_push_takes_the_built_one(workspace, harness, monkeypatch):
    built = []
    monkeypatch.setattr(tool, "build", lambda uri, tag, **_: built.append(tag) or tool.write(
        {"image": f"{uri}:{tag}", "pushed": False}))
    assert tool.main(["build", "--repository-uri", URI, "--environment", "np", "--harness", str(harness),
                      "--sdk-release", "release"]) == 0
    module, live = tool.live_register("np", harness)
    for tag in ("dev-1", "dev-7", "other"):
        live.record("images", f"aigp-np-onboarding-agent:{tag}", module.ImageRecord,
                    repository="aigp-np-onboarding-agent", tag=tag)
    assert tool.main(["build", "--repository-uri", URI, "--environment", "np", "--harness", str(harness),
                      "--sdk-release", "release"]) == 0
    assert built == ["dev-1", "dev-8"]
    assert tool.built_tag(URI) == "dev-8"
    with pytest.raises(tool.BuildError, match="unpushed build"):
        tool.built_tag(URI.replace("agent", "other"))


def test_main_stops_with_a_message_instead_of_a_traceback(workspace, capsys):
    (workspace / "bundle.expected.json").unlink()
    assert tool.main(["build", "--repository-uri", URI, "--tag", "dev-1", "--environment", "np",
                      "--sdk-release", "r"]) == 1
    assert "STOP: the signed bundle is missing" in capsys.readouterr().err


def test_build_needs_the_signed_release_and_never_looks_for_a_harness_checkout(workspace, capsys):
    assert tool.main(["build", "--repository-uri", URI, "--tag", "dev-1", "--environment", "np"]) == 1
    assert "STOP: build needs --sdk-release" in capsys.readouterr().err
