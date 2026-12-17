"""Application layers preserve approved bytes without executing or replacing owners."""

import base64
import csv
import hashlib
import importlib.util
import io
import json
import stat
import zipfile
from pathlib import Path

import pytest

from aigp_console_api.providers.aws.approved_adapters import installed_tree

ROOT = Path(__file__).resolve().parents[4]
SPEC = importlib.util.spec_from_file_location(
    "application_layer_builder", ROOT / "apps/console/infra/tools/build_application_layer.py")
builder = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(builder)


def wheel(tmp_path, *, distribution="owned-application", root="owned_application", version="1.0.0",
          extras=None, pure="true", tag="py3-none-any", corrupt_record=False, modes=None,
          metadata_extra="", filename=None):
    dist_info = distribution.replace("-", "_") + "-" + version + ".dist-info"
    files = {root + "/__init__.py": b"raise RuntimeError('this build must not execute consumer code')\n",
             root + "/adapter.py": b"def create_adapter(config): return {}\n",
             dist_info + "/METADATA": (
                 f"Metadata-Version: 2.3\nName: {distribution}\nVersion: {version}\n{metadata_extra}\n").encode(),
             dist_info + "/WHEEL": (
                 f"Wheel-Version: 1.0\nRoot-Is-Purelib: {pure}\nTag: {tag}\n").encode()}
    files.update(extras or {})
    stream = io.StringIO()
    writer = csv.writer(stream, lineterminator="\n")
    for name, data in files.items():
        digest = base64.urlsafe_b64encode(hashlib.sha256(data).digest()).decode().rstrip("=")
        writer.writerow((name, "sha256=" + ("wrong" if corrupt_record else digest), str(len(data))))
    writer.writerow((dist_info + "/RECORD", "", ""))
    files[dist_info + "/RECORD"] = stream.getvalue().encode()
    path = tmp_path / (filename or f"{distribution.replace('-', '_')}-{version}-py3-none-any.whl")
    with zipfile.ZipFile(path, "w") as archive:
        for name, data in files.items():
            info = zipfile.ZipInfo(name)
            info.create_system = 3
            info.external_attr = (modes or {}).get(name, stat.S_IFREG | 0o644) << 16
            archive.writestr(info, data)
    return path, hashlib.sha256(path.read_bytes()).hexdigest()


def test_portable_layer_preserves_metadata_hash_and_exact_sdk_installed_tree(tmp_path, monkeypatch):
    artifact, sha = wheel(tmp_path, metadata_extra="Requires-Dist: aigp-agentic-harness==0.4.0\n")
    output, receipt = tmp_path / "layer.zip", tmp_path / "receipt.json"
    result = builder.build([(artifact, sha)], output, receipt)
    assert result["dependency_installation"] == "none"
    approved = result["distributions"][0]
    assert approved["distribution"] == "owned-application" and approved["version"] == "1.0.0"
    assert approved["package_artifact_digest"] == "sha256:" + sha
    assert approved["requires_dist"] == ["aigp-agentic-harness==0.4.0"]
    with zipfile.ZipFile(output) as layer:
        assert all(name.startswith("python/") for name in layer.namelist())
        assert "python/owned_application-1.0.0.dist-info/RECORD" in layer.namelist()
        layer.extractall(tmp_path / "extracted")
    monkeypatch.syspath_prepend(str(tmp_path / "extracted/python"))
    distribution, digest, owned = installed_tree("owned-application")
    assert distribution.version == "1.0.0" and digest == approved["tree_digest"] and owned
    # Metadata inventory inspection never imports the deliberately raising module.
    assert "owned_application" not in __import__("sys").modules
    assert json.loads(receipt.read_text()) == result


def test_zip_is_reproducible_and_existing_outputs_never_overwritten(tmp_path):
    artifact, sha = wheel(tmp_path)
    first = builder.build([(artifact, sha)], tmp_path / "one.zip", tmp_path / "one.json")
    second = builder.build([(artifact, sha)], tmp_path / "two.zip", tmp_path / "two.json")
    assert first == second and (tmp_path / "one.zip").read_bytes() == (tmp_path / "two.zip").read_bytes()
    with pytest.raises(ValueError):
        builder.build([(artifact, sha)], tmp_path / "one.zip", tmp_path / "one.json")


@pytest.mark.parametrize("extras", [
    {"../escape.py": b"bad"}, {"/absolute.py": b"bad"}, {"C:/drive.py": b"bad"},
    {"owned_application\\evil.py": b"bad"},
    {"owned_application/native.so": b"native"}, {"owned_application/native.pyd": b"native"},
    {"owned_application/hidden.txt": b"\x7fELF\x00native"},
    {"owned_application/code.pyc": b"compiled"},
    {"owned_application.pth": b"import os"},
    {"owned_application/__INIT__.py": b"case overlap"},
    {"owned_application": b"file-dir overlap"},
    {"owned_application.data/scripts/run": b"unapproved installation scheme"},
])
def test_unsafe_members_rejected_before_output(tmp_path, extras):
    artifact, sha = wheel(tmp_path, extras=extras)
    with pytest.raises(ValueError):
        builder.build([(artifact, sha)], tmp_path / "layer.zip", tmp_path / "receipt.json")
    assert not (tmp_path / "layer.zip").exists() and not (tmp_path / "receipt.json").exists()


@pytest.mark.parametrize("root", ["os", "httpx", "cryptography", "boto3", "aigp_console_api", "agentic_harness"])
def test_platform_and_stdlib_import_roots_cannot_be_replaced(tmp_path, root):
    artifact, sha = wheel(tmp_path, root=root)
    with pytest.raises(ValueError):
        builder.inspect_wheel(artifact, sha)


def test_actual_platform_inventory_guards_additional_dependency_roots(tmp_path):
    platform = tmp_path / "platform"
    platform.mkdir()
    (platform / "additional_dependency").mkdir()
    artifact, sha = wheel(tmp_path, root="additional_dependency")
    with pytest.raises(ValueError):
        builder.build([(artifact, sha)], tmp_path / "layer.zip", tmp_path / "receipt.json",
                      platform_site_packages=platform)


@pytest.mark.parametrize("kwargs", [
    {"pure": "false"}, {"tag": "cp312-cp312-linux_aarch64"},
    {"corrupt_record": True}, {"distribution": "aigp-agentic-harness", "root": "different_import"},
    {"metadata_extra": "Name: duplicate-distribution"},
    {"filename": "owned_application-2.0.0-py3-none-any.whl"},
])
def test_wheel_metadata_release_and_record_are_independently_verified(tmp_path, kwargs):
    artifact, sha = wheel(tmp_path, **kwargs)
    with pytest.raises(ValueError):
        builder.inspect_wheel(artifact, sha)


def test_exact_wheel_hash_symlink_and_overlapping_roots_are_rejected(tmp_path):
    first, sha = wheel(tmp_path)
    with pytest.raises(ValueError):
        builder.inspect_wheel(first, "a" * 64)
    linked = tmp_path / "linked.whl"
    linked.symlink_to(first)
    with pytest.raises(ValueError):
        builder.inspect_wheel(linked, sha)
    second, second_sha = wheel(tmp_path, distribution="other-distribution")
    with pytest.raises(ValueError):
        builder.build([(first, sha), (second, second_sha)], tmp_path / "layer.zip", tmp_path / "receipt.json")
    bad, bad_sha = wheel(tmp_path, modes={"owned_application/adapter.py": stat.S_IFLNK | 0o777})
    with pytest.raises(ValueError):
        builder.inspect_wheel(bad, bad_sha)


def test_two_disjoint_wheels_keep_separate_approved_installation_receipts(tmp_path):
    one, one_sha = wheel(tmp_path)
    two, two_sha = wheel(tmp_path, distribution="other-distribution", root="other_application")
    result = builder.build([(one, one_sha), (two, two_sha)], tmp_path / "layer.zip", tmp_path / "receipt.json")
    assert {row["distribution"] for row in result["distributions"]} == {"owned-application", "other-distribution"}
    assert all(row["tree_digest"].startswith("sha256:") for row in result["distributions"])


def test_duplicate_archive_member_and_unowned_record_entry_are_rejected(tmp_path):
    artifact, _sha = wheel(tmp_path)
    with pytest.warns(UserWarning), zipfile.ZipFile(artifact, "a") as archive:
        archive.writestr("owned_application/adapter.py", b"different")
    with pytest.raises(ValueError):
        builder.inspect_wheel(artifact, hashlib.sha256(artifact.read_bytes()).hexdigest())
