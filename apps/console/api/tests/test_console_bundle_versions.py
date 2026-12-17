"""Controlled local wheels exercise independent API/SDK selection, not signing."""
import csv
import importlib.util
import json
import zipfile
from pathlib import Path
from urllib.parse import unquote, urlparse

import pytest

ROOT = Path(__file__).resolve().parents[4]
SPEC = importlib.util.spec_from_file_location(
    "versioned_console_bundle", ROOT / "apps/console/infra/tools/build_bundle.py")
builder = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(builder)


def project(root, version="0.4.0", *, name="aigp-console-api", dynamic=False):
    path = root / "apps/console/api/pyproject.toml"
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(f'[project]\nname = "{name}"\nversion = "{version}"\n'
                    + ('dynamic = ["version"]\n' if dynamic else ""))


def wheel(directory, name="aigp-console-api", version="0.4.0", *, suffix="py3-none-any",
          metadata=None, duplicate=False):
    directory.mkdir(parents=True, exist_ok=True)
    normalized = name.replace("-", "_")
    path = directory / f"{normalized}-{version}-{suffix}.whl"
    with zipfile.ZipFile(path, "w") as archive:
        archive.writestr(f"{normalized}-{version}.dist-info/METADATA",
                        metadata if metadata is not None else f"Name: {name}\nVersion: {version}\n")
        if duplicate:
            archive.writestr("another.dist-info/METADATA", f"Name: {name}\nVersion: {version}\n")
    return path


@pytest.mark.parametrize("sdk_version", ["0.4.0", "0.4.1", "0.4.2"])
def test_build_records_api_project_version_separately_from_signed_sdk_selection(tmp_path, monkeypatch,
                                                                            sdk_version):
    root = tmp_path / "source"
    project(root)
    sdk = tmp_path / "controlled-sdk"
    sdk_paths = [wheel(sdk, name, sdk_version) for name in sorted(builder.SDK_DISTRIBUTIONS)]
    sdk_assets = {path.name: builder.digest(path) for path in sdk_paths}
    requirements = root / "apps/console/infra/requirements.lambda.in"
    requirements.parent.mkdir(parents=True, exist_ok=True)
    requirements.write_text("\n".join(f"{name}==0.4.0" for name in
                                     ["aigp-console-api", *sorted(builder.SDK_DISTRIBUTIONS)]) + "\n")
    key = tmp_path / "controlled-public-key"
    key.write_bytes(b"local fixture; release trust verification is independently tested")
    output = tmp_path / "bundle"
    head = "a" * 40
    commands = []

    def run(*args):
        commands.append(args)
        if args[:2] == ("uv", "build"):
            wheel(Path(args[args.index("--out-dir") + 1]))
        elif args[:3] == ("uv", "pip", "compile"):
            Path(args[args.index("--output-file") + 1]).write_text(Path(args[3]).read_text())
        elif args[:3] == ("uv", "pip", "install"):
            target = Path(args[args.index("--target") + 1])
            target.mkdir()
            (target / "controlled.py").write_text("# local build fixture\n")
            # Model the installer's generated origin and ownership metadata so
            # the real portability normalizer remains part of this build test.
            inputs = Path(args[args.index("-r") + 1]).read_text().splitlines()
            for line in inputs:
                if " @ file:" not in line:
                    continue
                path = Path(unquote(urlparse(line.split(" @ ", 1)[1]).path))
                with zipfile.ZipFile(path) as archive:
                    metadata = next(name for name in archive.namelist()
                                    if name.endswith(".dist-info/METADATA"))
                    metadata_body = archive.read(metadata)
                info = target / metadata.removesuffix("METADATA")
                info.mkdir()
                (target / metadata).write_bytes(metadata_body)
                origin = info / "direct_url.json"
                origin_body = json.dumps({"url": path.resolve().as_uri(),
                                          "archive_info": {}}).encode()
                origin.write_bytes(origin_body)
                record = info / "RECORD"
                with record.open("w", newline="") as stream:
                    csv.writer(stream).writerows([
                        [metadata, builder.record_hash(metadata_body), str(len(metadata_body))],
                        [origin.relative_to(target).as_posix(), builder.record_hash(origin_body),
                         str(len(origin_body))],
                        [record.relative_to(target).as_posix(), "", ""],
                    ])
        else:
            pytest.fail(f"Unexpected build command: {args}")

    monkeypatch.setattr(builder, "ROOT", root)
    monkeypatch.setattr(builder, "revision", lambda: head)
    monkeypatch.setattr(builder, "release_wheels", lambda *_, **__: (sdk_version, sdk_assets))
    monkeypatch.setattr(builder, "run", run)
    monkeypatch.setattr(builder, "verify_installed_sdk", lambda *_: None)
    monkeypatch.setattr(builder, "verify_runtime_schema_dependencies", lambda *_: {"controlled": True})
    monkeypatch.setattr(builder, "verify_native_architecture", lambda *_: [])
    monkeypatch.setattr(builder, "build_web", lambda *_: {})
    builder.build(sdk, output, key, "np")

    manifest = json.loads((output / "bundle.json").read_text())
    assert manifest["sdk_version"] == sdk_version
    assert manifest["console_api_version"] == "0.4.0"
    assert manifest["source_revision"] == head
    inputs = (output / "lambda.exact-inputs.txt").read_text()
    assert "aigp_console_api-0.4.0-py3-none-any.whl" in inputs
    for path in sdk_paths:
        assert path.resolve().as_uri() in inputs
    assert len(commands) == 3
    removed = manifest["portable_installation"]["removed_local_installer_metadata"]
    assert len(removed) == len(sdk_paths) + 1
    with zipfile.ZipFile(output / "console-lambda.zip") as archive:
        assert not set(removed).intersection(archive.namelist())
        for name in archive.namelist():
            if name.endswith(".dist-info/RECORD"):
                for row in csv.reader(archive.read(name).decode().splitlines()):
                    if row[1]:
                        body = archive.read(row[0])
                        assert row[1:] == [builder.record_hash(body), str(len(body))]


@pytest.mark.parametrize("version,name,dynamic", [
    ("v0.4.0", "aigp-console-api", False),
    ("0.4.0", "another-project", False),
    ("0.4.0", "aigp-console-api", True),
])
def test_project_must_have_exact_static_api_identity(tmp_path, version, name, dynamic):
    project(tmp_path, version, name=name, dynamic=dynamic)
    with pytest.raises(ValueError, match="exact static"):
        builder.console_api_version(tmp_path)


@pytest.mark.parametrize("metadata", [
    "Name: another-project\nVersion: 0.4.0\n",
    "Name: aigp-console-api\nVersion: 0.4.1\n",
    "Name: aigp-console-api\n",
    "Name: aigp-console-api\nName: aigp-console-api\nVersion: 0.4.0\n",
    "Name: aigp-console-api\nVersion: 0.4.0\nVersion: 0.4.0\n",
])
def test_filename_cannot_conceal_wrong_or_ambiguous_metadata(tmp_path, metadata):
    wheel(tmp_path, metadata=metadata)
    with pytest.raises(ValueError, match="metadata differs"):
        builder.select_console_wheel(tmp_path, "0.4.0")


@pytest.mark.parametrize("name,version", [
    ("aigp-console-api", "0.4.1"),
    ("another-project", "0.4.0"),
])
def test_wrong_output_wheel_identity_is_rejected(tmp_path, name, version):
    wheel(tmp_path, name, version)
    with pytest.raises(ValueError, match="filename differs"):
        builder.select_console_wheel(tmp_path, "0.4.0")


def test_multiple_api_wheels_are_not_arbitrarily_selected(tmp_path):
    wheel(tmp_path)
    wheel(tmp_path, suffix="py2.py3-none-any")
    with pytest.raises(ValueError, match="one exact-version"):
        builder.select_console_wheel(tmp_path, "0.4.0")


def test_stale_other_api_version_also_rejects_selection(tmp_path):
    wheel(tmp_path)
    wheel(tmp_path, version="0.4.1")
    with pytest.raises(ValueError, match="one exact-version"):
        builder.select_console_wheel(tmp_path, "0.4.0")


def test_missing_wheel_rejected(tmp_path):
    with pytest.raises(ValueError, match="one exact-version"):
        builder.select_console_wheel(tmp_path, "0.4.0")


def test_multiple_metadata_records_rejected(tmp_path):
    wheel(tmp_path, duplicate=True)
    with pytest.raises(ValueError, match="one distribution"):
        builder.select_console_wheel(tmp_path, "0.4.0")


def test_signed_sdk_filename_must_also_match_its_actual_metadata(tmp_path):
    path = wheel(tmp_path, "aigp-agentic-harness", "0.4.1",
                 metadata="Name: aigp-agentic-harness\nVersion: 0.4.0\n")
    with pytest.raises(ValueError, match="metadata differs"):
        builder.verify_wheel_identity(path, name="aigp-agentic-harness", version="0.4.1")
