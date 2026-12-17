"""Deployment closure checks use actual distribution metadata, never host imports."""
import base64
import csv
import hashlib
import importlib.metadata
import importlib.util
import shutil
import struct
import zipfile
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[4]
SPEC = importlib.util.spec_from_file_location(
    "runtime_schema_bundle", ROOT / "apps/console/infra/tools/build_bundle.py")
builder = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(builder)


@pytest.fixture
def packaged(tmp_path):
    """Real installed metadata/source plus an explicitly controlled ARM header."""
    target = tmp_path / "lambda"
    target.mkdir()
    for name in ("jsonschema", "jsonschema-specifications", "referencing", "attrs",
                 "rpds-py", "typing-extensions"):
        distribution = importlib.metadata.distribution(name)
        for item in distribution.files:
            relative = Path(str(item))
            if relative.is_absolute() or ".." in relative.parts:
                continue
            source = Path(distribution.locate_file(item))
            if source.is_file():
                destination = target / relative
                destination.parent.mkdir(parents=True, exist_ok=True)
                shutil.copyfile(source, destination)
    original = next((target / "rpds").glob("*.so"))
    native = original.with_name("rpds.cpython-312-aarch64-linux-gnu.so")
    original.unlink()
    header = bytearray(20)
    header[:6] = b"\x7fELF\x02\x01"
    struct.pack_into("<H", header, 18, 183)
    native.write_bytes(header + b"controlled header; not a provider runtime execution")
    record = next(target.glob("rpds_py-*.dist-info/RECORD"))
    rows = list(csv.reader(record.read_text().splitlines()))
    for row in rows:
        if row[0].startswith("rpds/") and row[0].endswith(".so"):
            row[:] = [native.relative_to(target).as_posix(), "sha256=" + base64.urlsafe_b64encode(
                hashlib.sha256(native.read_bytes()).digest()).decode().rstrip("="), str(native.stat().st_size)]
    with record.open("w", newline="") as stream:
        csv.writer(stream).writerows(rows)
    wheel = tmp_path / "console.whl"
    with zipfile.ZipFile(wheel, "w") as archive:
        archive.writestr("aigp_console_api-0.4.0.dist-info/METADATA",
                        "Name: aigp-console-api\nVersion: 0.4.0\nRequires-Dist: jsonschema==4.26.0\n")
    return target, wheel


def test_target_closure_has_real_metadata_resources_and_python312_conditional_dependency(packaged):
    target, wheel = packaged
    result = builder.verify_runtime_schema_dependencies(target, wheel)
    versions = {item["name"]: item["version"] for item in result["distributions"]}
    assert versions["jsonschema"] == "4.26.0"
    assert "typing-extensions" in versions
    assert result["rpds_native_extension"].endswith("aarch64-linux-gnu.so")


@pytest.mark.parametrize("missing", [
    "jsonschema", "jsonschema/validators.py", "jsonschema/exceptions.py",
    "jsonschema_specifications", "jsonschema_specifications/schemas/draft202012/metaschema.json",
    "referencing", "referencing/_core.py", "attr", "attrs", "rpds", "typing_extensions.py",
])
def test_incomplete_packaged_runtime_fails_despite_developer_dependencies(packaged, missing):
    target, wheel = packaged
    path = target / missing
    shutil.rmtree(path) if path.is_dir() else path.unlink()
    with pytest.raises(ValueError, match="absent|incomplete|unsafe|inventory"):
        builder.verify_runtime_schema_dependencies(target, wheel)


@pytest.mark.parametrize("dependency", [
    "", "jsonschema>=4.26.0", 'jsonschema==4.26.0; extra == "dev"', "jsonschema==4.25.0",
])
def test_console_wheel_must_declare_exact_validator_as_base_runtime_dependency(packaged, dependency):
    target, wheel = packaged
    with zipfile.ZipFile(wheel, "w") as archive:
        archive.writestr("aigp_console_api-0.4.0.dist-info/METADATA",
                        "Name: aigp-console-api\nVersion: 0.4.0\n"
                        + (f"Requires-Dist: {dependency}\n" if dependency else ""))
    with pytest.raises(ValueError, match="base runtime"):
        builder.verify_runtime_schema_dependencies(target, wheel)


def test_target_only_resolution_cannot_borrow_validator_from_host(packaged, tmp_path):
    _, wheel = packaged
    empty = tmp_path / "empty"
    empty.mkdir()
    with pytest.raises(ValueError, match="absent"):
        builder.verify_runtime_schema_dependencies(empty, wheel)


def test_modified_packaged_validator_bytes_fail_record_integrity(packaged):
    target, wheel = packaged
    (target / "jsonschema/validators.py").write_text("raise RuntimeError('modified')\n")
    with pytest.raises(ValueError, match="differs from its inventory"):
        builder.verify_runtime_schema_dependencies(target, wheel)


@pytest.mark.parametrize("header", [b"\xcf\xfa\xed\xfe" + bytes(16), b"\x7fELF", bytes(20)])
def test_rpds_native_payload_must_be_linux64_arm64(tmp_path, header):
    (tmp_path / "rpds.so").write_bytes(header)
    with pytest.raises(ValueError, match="Linux ARM64"):
        builder.verify_native_architecture(tmp_path)


def test_closed_schema_semantics_accept_valid_input_and_reject_unknown_fields_and_bad_types():
    import jsonschema
    schema = {"type": "object", "properties": {"amount": {"type": "number", "minimum": 0}},
              "required": ["amount"], "additionalProperties": False}
    validator = jsonschema.Draft202012Validator(schema)
    validator.validate({"amount": 1})
    for value in ({"amount": "1"}, {"amount": -1}, {"amount": 1, "owner_override": "other"}, {}):
        with pytest.raises(jsonschema.ValidationError):
            validator.validate(value)
