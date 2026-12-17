"""Hosting installation metadata must remain portable and hash-consistent."""
from __future__ import annotations

import base64
import csv
import hashlib
import importlib.util
import io
import json
import os
import subprocess
import sys
import zipfile
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[4]
SPEC = importlib.util.spec_from_file_location(
    "portable_hosting_builder", ROOT / "apps/console/infra/tools/build_bundle.py")
BUILDER = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(BUILDER)

BODY = b"\nimport json, sys\nprint(json.dumps(sys.argv[1:]))\n"
DIRECT = b"#!/home/build/python/bin/python3.12\n" + BODY
WRAPPED = b"#!/bin/sh\n'''exec' '/other build/python3' \"$0\" \"$@\"\n' '''\n" + BODY
PORTABLE = b"#!/usr/bin/env python3.12\n" + BODY


def encoded_hash(content):
    return "sha256=" + base64.urlsafe_b64encode(hashlib.sha256(content).digest()).rstrip(b"=").decode()


def installation(target, launcher, *, local_origin=True):
    (target / "bin").mkdir(parents=True)
    (target / "bin/command").write_bytes(launcher)
    info = target / "example-1.0.dist-info"
    info.mkdir()
    wheel = target.parent / "example-1.0-py3-none-any.whl"
    with zipfile.ZipFile(wheel, "w") as archive:
        archive.writestr("example-1.0.dist-info/METADATA", "Name: example\nVersion: 1.0\n")
    (info / "METADATA").write_text("Name: example\nVersion: 1.0\n")
    metadata = json.dumps({"url": wheel.resolve().as_uri(), "archive_info": {}}).encode()
    rows = [
        ["bin/command", encoded_hash(launcher), str(len(launcher))],
        ["example-1.0.dist-info/METADATA", encoded_hash((info / "METADATA").read_bytes()),
         str((info / "METADATA").stat().st_size)],
        ["example-1.0.dist-info/RECORD", "", ""],
    ]
    if local_origin:
        (info / "direct_url.json").write_bytes(metadata)
        rows.append(["example-1.0.dist-info/direct_url.json", encoded_hash(metadata), str(len(metadata))])
        cache = b'{"timestamp":{"secs_since_epoch":100,"nanos_since_epoch":0}}\n'
        (info / "uv_cache.json").write_bytes(cache)
        rows.append(["example-1.0.dist-info/uv_cache.json", encoded_hash(cache), str(len(cache))])
    record = info / "RECORD"
    with record.open("w", newline="") as stream:
        csv.writer(stream).writerows(rows)
    return wheel, record


def contents(target):
    return {path.relative_to(target).as_posix(): path.read_bytes()
            for path in target.rglob("*") if path.is_file()}


def archive_bytes(target):
    stream = io.BytesIO()
    with zipfile.ZipFile(stream, "w", compression=zipfile.ZIP_DEFLATED) as archive:
        for name, body in sorted(contents(target).items()):
            member = zipfile.ZipInfo(name, date_time=(1980, 1, 1, 0, 0, 0))
            member.compress_type = zipfile.ZIP_DEFLATED
            archive.writestr(member, body)
    return stream.getvalue()


def test_different_host_paths_and_installer_wrappers_produce_identical_archives(tmp_path):
    first, second = tmp_path / "first host/target", tmp_path / "second host/target"
    first_wheel, _ = installation(first, DIRECT)
    second_wheel, _ = installation(second, WRAPPED)
    assert archive_bytes(first) != archive_bytes(second)
    left = BUILDER.normalize_installer_artifacts(first, (first_wheel,))
    right = BUILDER.normalize_installer_artifacts(second, (second_wheel,))
    assert left == right == {
        "portable_python_scripts": ["bin/command"],
        "removed_local_installer_metadata": [
            "example-1.0.dist-info/direct_url.json", "example-1.0.dist-info/uv_cache.json"],
    }
    assert archive_bytes(first) == archive_bytes(second)
    assert (first / "bin/command").read_bytes() == PORTABLE
    for row in csv.reader(io.StringIO((first / "example-1.0.dist-info/RECORD").read_text())):
        assert not row[0].endswith(("direct_url.json", "uv_cache.json"))
        if row[1]:
            body = (first / row[0]).read_bytes()
            assert row[1:] == [encoded_hash(body), str(len(body))]


@pytest.mark.parametrize("script", [DIRECT, WRAPPED, PORTABLE])
def test_launcher_executes_unchanged_body_and_its_record_verifies(tmp_path, script):
    _, record = installation(tmp_path / "target", script, local_origin=False)
    target = tmp_path / "target"
    BUILDER.normalize_installer_artifacts(target)
    assert (target / "bin/command").read_bytes() == PORTABLE
    assert next(csv.reader(io.StringIO(record.read_text()))) == [
        "bin/command", encoded_hash(PORTABLE), str(len(PORTABLE))]
    after = contents(target)
    BUILDER.normalize_installer_artifacts(target)
    assert after == contents(target)
    interpreter = tmp_path / "interpreter"
    interpreter.mkdir()
    (interpreter / "python3.12").symlink_to(sys.executable)
    command = target / "bin/command"
    command.chmod(0o755)
    result = subprocess.run(
        [str(command), "argument with spaces", "$literal"], capture_output=True, text=True,
        env={**os.environ, "PATH": str(interpreter)}, check=True)
    assert json.loads(result.stdout) == ["argument with spaces", "$literal"]


@pytest.mark.parametrize("fault", [
    "missing-owner", "duplicate-owner", "wrong-script-hash", "wrong-script-size",
    "malformed-record", "interpreter-options", "changed-wrapper", "wrong-origin",
    "origin-hash", "missing-origin", "embedded-wheel-origin", "script-symlink",
    "record-symlink", "origin-symlink", "cache-hash", "missing-cache",
    "cache-symlink", "unchanged-payload-hash", "unsafe-record-path",
    "duplicate-payload-row", "unrecorded-symlink",
])
def test_bad_headers_metadata_or_ownership_fail_before_any_mutation(tmp_path, fault):
    target = tmp_path / "target"
    wheel, record = installation(target, DIRECT)
    origin = target / "example-1.0.dist-info/direct_url.json"
    if fault == "missing-owner":
        record.unlink()
    elif fault == "duplicate-owner":
        other = target / "other-1.0.dist-info"
        other.mkdir()
        (other / "RECORD").write_bytes(record.read_bytes())
    elif fault == "wrong-script-hash":
        record.write_text(record.read_text().replace(encoded_hash(DIRECT), "sha256=invalid"))
    elif fault == "wrong-script-size":
        record.write_text(record.read_text().replace(str(len(DIRECT)), "1"))
    elif fault == "malformed-record":
        record.write_text("bin/command,missing size\n")
    elif fault == "interpreter-options":
        (target / "bin/command").write_bytes(b"#!/usr/bin/python3.12 -I\n" + BODY)
    elif fault == "changed-wrapper":
        (target / "bin/command").write_bytes(WRAPPED.replace(b'"$@"', b'"other argument"'))
    elif fault == "wrong-origin":
        origin.write_text('{"url":"file:///different.whl","archive_info":{}}')
    elif fault == "origin-hash":
        record.write_text(record.read_text().replace(encoded_hash(origin.read_bytes()), "sha256=invalid"))
    elif fault == "missing-origin":
        origin.unlink()
    elif fault == "embedded-wheel-origin":
        with zipfile.ZipFile(wheel, "a") as archive:
            archive.writestr("example-1.0.dist-info/direct_url.json", origin.read_bytes())
    elif fault == "cache-hash":
        cache = target / "example-1.0.dist-info/uv_cache.json"
        record.write_text(record.read_text().replace(encoded_hash(cache.read_bytes()), "sha256=invalid"))
    elif fault == "missing-cache":
        (target / "example-1.0.dist-info/uv_cache.json").unlink()
    elif fault == "unchanged-payload-hash":
        (target / "example-1.0.dist-info/METADATA").write_text("tampered payload")
    elif fault == "unsafe-record-path":
        record.write_text(record.read_text() + "../outside,sha256=invalid,1\n")
    elif fault == "unrecorded-symlink":
        outside = tmp_path / "outside"
        outside.write_bytes(b"outside data")
        (target / "unrecorded").symlink_to(outside)
    elif fault == "duplicate-payload-row":
        row = next(row for row in record.read_text().splitlines() if ".dist-info/METADATA," in row)
        record.write_text(record.read_text() + row + "\n")
    else:
        path = {"script-symlink": target / "bin/command", "record-symlink": record,
                "origin-symlink": origin,
                "cache-symlink": target / "example-1.0.dist-info/uv_cache.json"}[fault]
        outside = tmp_path / "outside"
        outside.write_bytes(path.read_bytes())
        path.unlink()
        path.symlink_to(outside)
    before = contents(target)
    with pytest.raises(ValueError):
        BUILDER.normalize_installer_artifacts(target, (wheel,))
    assert before == contents(target)


def test_unselected_origin_metadata_and_non_python_files_are_preserved(tmp_path):
    target = tmp_path / "target"
    installation(target, DIRECT)
    (target / "bin/native").write_bytes(b"\x7fELF\x00\xff")
    (target / "bin/shell").write_bytes(b"#!/bin/sh\nprintf 'unchanged'\n")
    before = contents(target)
    report = BUILDER.normalize_installer_artifacts(target)
    assert report["removed_local_installer_metadata"] == []
    after = contents(target)
    for name in ["bin/native", "bin/shell", "example-1.0.dist-info/direct_url.json"]:
        assert before[name] == after[name]


@pytest.mark.parametrize("fault", [
    "leading-dot", "repeated-separator", "internal-dot", "trailing-separator",
    "null-byte", "shared-payload", "missing-self",
])
def test_record_paths_and_ownership_are_unambiguous_before_normalization(tmp_path, fault):
    target = tmp_path / "target"
    wheel, record = installation(target, DIRECT)
    with record.open(newline="") as stream:
        rows = list(csv.reader(stream))
    payload = "example-1.0.dist-info/METADATA"
    if fault == "shared-payload":
        other = target / "other-1.0.dist-info"
        other.mkdir()
        with (other / "RECORD").open("w", newline="") as stream:
            csv.writer(stream).writerows([
                next(row for row in rows if row[0] == payload),
                ["other-1.0.dist-info/RECORD", "", ""],
            ])
    elif fault == "missing-self":
        rows = [row for row in rows if row[0] != "example-1.0.dist-info/RECORD"]
    else:
        alias = {
            "leading-dot": "./" + payload,
            "repeated-separator": payload.replace("/", "//"),
            "internal-dot": payload.replace("/", "/./"),
            "trailing-separator": payload + "/",
            "null-byte": payload + "\0",
        }[fault]
        next(row for row in rows if row[0] == payload)[0] = alias
    with record.open("w", newline="") as stream:
        csv.writer(stream).writerows(rows)
    before = contents(target)
    with pytest.raises(ValueError):
        BUILDER.normalize_installer_artifacts(target, (wheel,))
    assert before == contents(target)


@pytest.mark.parametrize("kind", ["directory", "file", "symlink", "dangling-symlink"])
def test_full_build_rejects_existing_outputs_before_source_or_input_work(tmp_path, monkeypatch, kind):
    output = tmp_path / "reviewed-output"
    if kind == "directory":
        output.mkdir()
        (output / "bundle.json").write_text("reviewed evidence")
    elif kind == "file":
        output.write_text("reviewed evidence")
    else:
        target = tmp_path / "elsewhere"
        if kind == "symlink":
            target.mkdir()
            (target / "evidence").write_text("preserved")
        output.symlink_to(target, target_is_directory=True)
    before = contents(tmp_path)
    monkeypatch.setattr(
        BUILDER, "revision", lambda: pytest.fail("Existing outputs must be rejected first"))
    with pytest.raises(ValueError, match="already exists"):
        BUILDER.build(tmp_path / "sdk", output, tmp_path / "key", "np")
    assert before == contents(tmp_path)


def test_invalid_sdk_input_does_not_create_or_modify_an_output(tmp_path, monkeypatch):
    sdk = tmp_path / "sdk"
    sdk.mkdir()
    wheel = sdk / "reviewed.whl"
    wheel.write_bytes(b"changed wheel bytes")
    key = tmp_path / "key"
    key.write_bytes(b"public material")
    output = tmp_path / "output"
    monkeypatch.setattr(BUILDER, "revision", lambda: "a" * 40)
    monkeypatch.setattr(BUILDER, "release_wheels", lambda *args, **kwargs: ("0.4.4", {wheel.name: "0" * 64}))
    with pytest.raises(ValueError, match="SDK asset differs"):
        BUILDER.build(sdk, output, key, "np")
    assert not output.exists()


def test_archive_preserves_legitimate_json_named_like_installer_cache(tmp_path):
    target = tmp_path / "installation"
    wheel, record = installation(target, DIRECT)
    payload = target / "example/data/uv_cache.json"
    payload.parent.mkdir(parents=True)
    payload.write_bytes(b'{"application_data":true}\n')
    with record.open("a", newline="") as stream:
        csv.writer(stream).writerow([
            "example/data/uv_cache.json", encoded_hash(payload.read_bytes()), str(payload.stat().st_size)])
    BUILDER.normalize_installer_artifacts(target, (wheel,))
    archive = tmp_path / "bundle.zip"
    BUILDER.write_lambda_archive(target, archive)
    with zipfile.ZipFile(archive) as result:
        assert result.read("example/data/uv_cache.json") == payload.read_bytes()
        assert "example-1.0.dist-info/uv_cache.json" not in result.namelist()


def test_archive_rejects_unrecorded_symlink_before_creating_output(tmp_path):
    target = tmp_path / "installation"
    target.mkdir()
    outside = tmp_path / "outside"
    outside.write_bytes(b"outside data")
    (target / "unrecorded").symlink_to(outside)
    archive = tmp_path / "bundle.zip"
    with pytest.raises(ValueError, match="symbolic link"):
        BUILDER.write_lambda_archive(target, archive)
    assert not archive.exists() and outside.read_bytes() == b"outside data"


def test_normalizer_rejects_symlinked_installation_root_without_mutation(tmp_path):
    target = tmp_path / "installation"
    wheel, _ = installation(target, DIRECT)
    link = tmp_path / "selected"
    link.symlink_to(target, target_is_directory=True)
    before = contents(target)
    with pytest.raises(ValueError, match="regular directory"):
        BUILDER.normalize_installer_artifacts(link, (wheel,))
    assert contents(target) == before


def test_full_build_cli_preserves_and_rejects_dangling_output_link(tmp_path):
    output = tmp_path / "selected"
    missing = tmp_path / "absent"
    output.symlink_to(missing)
    result = subprocess.run(
        [sys.executable, str(ROOT / "apps/console/infra/tools/build_bundle.py"),
         "--sdk-bundle", "missing-wheels", "--release-public-key", "missing-key",
         "--environment", "np", "--output", "selected"],
        cwd=tmp_path, capture_output=True, text=True, check=False)
    assert result.returncode != 0 and "Bundle output already exists" in result.stderr
    assert output.is_symlink() and not missing.exists()
