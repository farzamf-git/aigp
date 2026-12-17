"""Demo hosting (sdk_release = "signed-candidate"): the KMS-signed candidate under the pinned trust anchor."""
import base64
import hashlib
import importlib.util
import json
import subprocess
import tomllib
from pathlib import Path

import pytest
from cryptography.exceptions import InvalidSignature
from cryptography.hazmat.primitives import hashes, serialization
from cryptography.hazmat.primitives.asymmetric import ec

ROOT = Path(__file__).resolve().parents[4]


def _load(name, path):
    spec = importlib.util.spec_from_file_location(name, path)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


builder = _load("signed_candidate_builder", ROOT / "apps/console/infra/tools/build_bundle.py")
VERSION = "0.4.5.dev0"
DISTRIBUTIONS = ("aigp_agentic_harness", "aigp_agentic_harness_delivery", "aigp_agentic_harness_testing")


@pytest.fixture
def candidate(tmp_path, monkeypatch):
    private = ec.generate_private_key(ec.SECP256R1())
    spki = private.public_key().public_bytes(serialization.Encoding.DER, serialization.PublicFormat.SubjectPublicKeyInfo)
    public_key = tmp_path / "release-public-key"
    public_key.write_bytes(spki)
    root = tmp_path / "repo"
    (root / "blueprints/release").mkdir(parents=True)
    (root / "blueprints/release/version.toml").write_text(f'version = "{VERSION}"\n')
    (root / "production").mkdir()
    (root / "production/hardening.toml").write_text('mode = "demo"\n[profiles.demo.platform]\nsdk_release = "signed-candidate"\n')
    artifacts = [{"distribution": name.replace("_", "-"), "filename": f"{name}-{VERSION}-py3-none-any.whl",
                  "kind": "wheel", "sha256": hashlib.sha256(name.encode()).hexdigest(), "size": 1} for name in DISTRIBUTIONS]
    manifest = {"schema_version": "3", "release_version": VERSION, "artifacts": artifacts,
                "evidence": {"source_provenance": {"clean": True, "repository": "agentic-harness", "revision": "a" * 40}}}
    bundle = tmp_path / "sdk"
    (bundle / "publication").mkdir(parents=True)

    def sign(document):
        payload = json.dumps(document).encode()
        (bundle / builder.SIGNED_MANIFEST).write_bytes(payload)
        (bundle / builder.SIGNED_MANIFEST_SIGNATURE).write_text(json.dumps({
            "algorithm": "ECDSA_SHA_256", "payload_sha256": hashlib.sha256(payload).hexdigest(),
            "signature_b64": base64.b64encode(private.sign(payload, ec.ECDSA(hashes.SHA256()))).decode()}))
    sign(manifest)
    return root, bundle, public_key, manifest, sign, hashlib.sha256(spki).hexdigest()


def test_signed_candidate_yields_the_three_exact_version_wheels(candidate):
    root, bundle, public_key, manifest, _, anchor = candidate
    version, wheels = builder.release_wheels(root, public_key, bundle, anchor=anchor)
    assert version == VERSION
    assert wheels == {item["filename"]: item["sha256"] for item in manifest["artifacts"]}


def test_changed_manifest_bytes_are_refused(candidate):
    root, bundle, public_key, _, _, anchor = candidate
    path = bundle / builder.SIGNED_MANIFEST
    path.write_bytes(path.read_bytes().replace(b'"clean": true', b'"clean": false'))
    with pytest.raises(ValueError, match="different candidate manifest"):
        builder.release_wheels(root, public_key, bundle, anchor=anchor)


def test_a_bad_signature_is_refused(candidate):
    root, bundle, public_key, _, _, anchor = candidate
    path = bundle / builder.SIGNED_MANIFEST_SIGNATURE
    envelope = json.loads(path.read_text())
    raw = bytearray(base64.b64decode(envelope["signature_b64"]))
    raw[-1] ^= 1
    envelope["signature_b64"] = base64.b64encode(raw).decode()
    path.write_text(json.dumps(envelope))
    with pytest.raises(InvalidSignature):
        builder.release_wheels(root, public_key, bundle, anchor=anchor)


def test_a_key_other_than_the_trust_anchor_is_refused(candidate):
    root, bundle, public_key, *_ = candidate
    with pytest.raises(ValueError, match="trust anchor"):
        builder.release_wheels(root, public_key, bundle, anchor="0" * 64)


@pytest.mark.parametrize("change", [
    lambda m: m.update(release_version="0.4.4"),
    lambda m: m["evidence"]["source_provenance"].update(clean=False),
    lambda m: m["artifacts"].pop(),
])
def test_a_signed_but_wrong_candidate_is_refused(candidate, change):
    root, bundle, public_key, manifest, sign, anchor = candidate
    change(manifest)
    sign(manifest)
    with pytest.raises(ValueError, match="candidate"):
        builder.release_wheels(root, public_key, bundle, anchor=anchor)


def test_an_unknown_sdk_release_source_fails_closed(candidate):
    root, bundle, public_key, _, _, anchor = candidate
    (root / "production/hardening.toml").write_text('mode = "demo"\n[profiles.demo.platform]\nsdk_release = "local"\n')
    with pytest.raises(ValueError, match="sdk_release"):
        builder.release_wheels(root, public_key, bundle, anchor=anchor)


def test_production_keeps_the_published_release():
    hardening = ROOT / "production/hardening.toml"
    profiles = tomllib.loads(hardening.read_text())["profiles"]
    assert profiles["production"]["platform"]["sdk_release"] == "published"
    assert profiles["demo"]["platform"]["sdk_release"] == "signed-candidate"


class FakeGit:
    """git diff --quiet: exit 0 when SDK sources match, 1 when they changed, 128 for an unknown revision."""

    def __init__(self, returncode):
        self.returncode, self.calls = returncode, []

    def __call__(self, argv, cwd=None, check=None):
        self.calls.append(argv)
        return subprocess.CompletedProcess(argv, self.returncode)


def test_a_candidate_with_the_sdk_sources_of_head_is_fresh(candidate):
    root, bundle, *_ = candidate
    git = FakeGit(0)
    assert builder.require_fresh_sdk_candidate(bundle / builder.SIGNED_MANIFEST, root=root, run=git) == "a" * 40
    assert git.calls == [["git", "diff", "--quiet", "a" * 40, "HEAD", "--", "sdk", "blueprints/release/version.toml"]]


@pytest.mark.parametrize(("returncode", "message"), [(1, "changed since then"), (128, "Cannot compare")])
def test_a_candidate_cut_before_sdk_changes_or_unknown_is_refused_with_the_rebuild(candidate, returncode, message):
    root, bundle, *_ = candidate
    with pytest.raises(builder.StaleSdkCandidate, match=message) as refused:
        builder.require_fresh_sdk_candidate(bundle / builder.SIGNED_MANIFEST, root=root, run=FakeGit(returncode))
    assert "agentic_harness_testing.publication candidate --repository-root ." in str(refused.value)


def test_a_candidate_without_an_exact_revision_is_refused_before_git(candidate):
    root, bundle, _, manifest, sign, anchor = candidate
    manifest["evidence"]["source_provenance"]["revision"] = "--output=/tmp/x"
    sign(manifest)
    git = FakeGit(0)
    with pytest.raises(builder.StaleSdkCandidate, match="no exact source revision"):
        builder.require_fresh_sdk_candidate(bundle / builder.SIGNED_MANIFEST, root=root, run=git)
    assert git.calls == []


def test_build_refuses_a_stale_candidate_before_writing_output(candidate, monkeypatch, tmp_path):
    root, bundle, public_key, *_ = candidate
    monkeypatch.setattr(builder, "ROOT", root)
    monkeypatch.setattr(builder, "revision", lambda: "b" * 40)
    monkeypatch.setattr(builder, "release_wheels", lambda *_, **__: (VERSION, {}))
    monkeypatch.setattr(builder.subprocess, "run", FakeGit(1))
    with pytest.raises(builder.StaleSdkCandidate, match="changed since then"):
        builder.build(bundle, tmp_path / "out", public_key, "np")
    assert not (tmp_path / "out").exists()
