"""Build a reviewed pure-Python application layer without dependency installation."""

from __future__ import annotations

import argparse
import base64
import csv
import hashlib
import io
import json
import re
import stat
import sys
import zipfile
from email.parser import BytesParser
from pathlib import Path, PurePosixPath

MAX_FILES = 4096
MAX_BYTES = 64 * 1024 * 1024
MAX_WHEELS = 8
RESERVED_ROOTS = frozenset({
    "aigp_console_api", "agentic_harness", "agentic_harness_delivery", "agentic_harness_testing",
    "boto3", "botocore", "s3transfer", "jmespath", "dateutil", "six", "urllib3",
    "fastapi", "starlette", "mangum", "uvicorn", "click", "httptools", "uvloop",
    "websockets", "watchfiles", "yaml", "dotenv", "pydantic", "pydantic_core",
    "typing_extensions", "typing_inspection", "annotated_types", "annotated_doc",
    "httpx", "httpcore", "anyio", "sniffio", "h11", "h2", "hpack", "hyperframe",
    "certifi", "idna", "requests", "charset_normalizer", "cryptography", "cffi", "_cffi_backend",
    "jwt", "temporalio", "opentelemetry", "wrapt", "protobuf", "google",
}) | sys.stdlib_module_names
RESERVED_DISTRIBUTIONS = frozenset({
    "aigp-console-api", "aigp-agentic-harness", "aigp-agentic-harness-delivery",
    "aigp-agentic-harness-testing", "boto3", "botocore", "fastapi", "pydantic",
    "httpx", "httpcore", "cryptography", "pyjwt", "uvicorn", "mangum",
})
NATIVE_SUFFIXES = (".so", ".pyd", ".dll", ".dylib", ".a", ".o", ".lib", ".wasm", ".pyc")
NATIVE_MAGIC = (b"\x7fELF", b"MZ", b"\xfe\xed\xfa\xce", b"\xfe\xed\xfa\xcf",
                b"\xce\xfa\xed\xfe", b"\xcf\xfa\xed\xfe", b"\xca\xfe\xba\xbe")


def normalized_name(value):
    if not isinstance(value, str) or re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9_.-]{0,127}", value) is None:
        raise ValueError("Wheel distribution name is invalid")
    return re.sub(r"[-_.]+", "-", value).lower()


def safe_path(value):
    if not isinstance(value, str) or "\\" in value or "\x00" in value \
            or not value.isascii() or any(ord(char) < 32 or ord(char) == 127 for char in value):
        raise ValueError("Wheel path is invalid")
    path = PurePosixPath(value)
    if path.is_absolute() or not path.parts or ":" in value \
            or any(part in ("", ".", "..") for part in value.rstrip("/").split("/")):
        raise ValueError("Wheel path escapes its installation root")
    return path


def platform_roots(site_packages=None):
    roots = set(RESERVED_ROOTS)
    if site_packages is not None:
        site_packages = Path(site_packages)
        if not site_packages.is_dir() or site_packages.is_symlink():
            raise ValueError("Platform site-packages inventory must be a real reviewed directory")
        for path in site_packages.iterdir():
            if path.is_symlink():
                raise ValueError("Platform import inventory cannot contain symlinks")
            name = path.name[:-3] if path.is_file() and path.suffix == ".py" else path.name
            if re.fullmatch(r"[A-Za-z_][A-Za-z0-9_]*", name):
                roots.add(name)
    return frozenset(roots)


def _one(headers, name):
    values = headers.get_all(name, [])
    if len(values) != 1 or not values[0]:
        raise ValueError("Wheel requires one exact " + name)
    return values[0]


def inspect_wheel(path, expected_sha256, *, reserved_roots=None):
    """Validate wheel bytes before any extraction or consumer import."""
    path = Path(path)
    if not path.is_file() or path.is_symlink() or path.stat().st_size > MAX_BYTES \
            or re.fullmatch(r"[a-f0-9]{64}", expected_sha256 or "") is None:
        raise ValueError("Wheel must be an exact bounded file with a reviewed SHA-256")
    payload = path.read_bytes()
    if hashlib.sha256(payload).hexdigest() != expected_sha256:
        raise ValueError("Application wheel differs from its approved SHA-256")
    reserved_roots = reserved_roots or RESERVED_ROOTS
    with zipfile.ZipFile(io.BytesIO(payload)) as wheel:
        infos = wheel.infolist()
        if not 0 < len(infos) <= MAX_FILES or sum(info.file_size for info in infos) > MAX_BYTES:
            raise ValueError("Application wheel inventory exceeds its approved bound")
        files, names, folded = {}, set(), set()
        for info in infos:
            relative = safe_path(info.filename)
            if info.filename in names or info.filename.casefold() in folded:
                raise ValueError("Wheel contains duplicate or case-overlapping paths")
            names.add(info.filename)
            folded.add(info.filename.casefold())
            mode = info.external_attr >> 16
            if stat.S_ISLNK(mode) or mode and stat.S_IFMT(mode) not in (0, stat.S_IFREG, stat.S_IFDIR) \
                    or info.flag_bits & 1:
                raise ValueError("Wheel cannot contain links, special files or encrypted members")
            if info.is_dir():
                continue
            if any(part.endswith(".data") for part in relative.parts) \
                    or relative.suffix.lower() in NATIVE_SUFFIXES \
                    or ".so." in relative.name.lower() or relative.suffix.lower() == ".pth":
                raise ValueError("Only portable purelib application files may enter the layer")
            content = wheel.read(info)
            if len(content) != info.file_size or content.startswith(NATIVE_MAGIC):
                raise ValueError("Application wheel contains native code or inconsistent bytes")
            files[str(relative)] = content
        info_roots = {PurePosixPath(name).parts[0] for name in files if ".dist-info/" in name}
        if len(info_roots) != 1:
            raise ValueError("Wheel requires exactly one distribution metadata directory")
        dist_info = next(iter(info_roots))
        metadata_path, wheel_path, record_path = (dist_info + "/" + name for name in ("METADATA", "WHEEL", "RECORD"))
        if any(name not in files for name in (metadata_path, wheel_path, record_path)):
            raise ValueError("Wheel distribution metadata is incomplete")
        if len(files[metadata_path]) > 256 * 1024:
            raise ValueError("Wheel distribution metadata exceeds its bounded declaration size")
        for name in files:
            if any(str(parent) in files for parent in PurePosixPath(name).parents if str(parent) != "."):
                raise ValueError("Wheel file and directory paths overlap")
        metadata = BytesParser().parsebytes(files[metadata_path])
        distribution, version = _one(metadata, "Name"), _one(metadata, "Version")
        normalized = normalized_name(distribution)
        if normalized in RESERVED_DISTRIBUTIONS or not version.isascii() \
                or re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9_.+!-]{0,127}", version) is None:
            raise ValueError("Wheel distribution would replace a platform owner")
        metadata_name, separator, metadata_version = dist_info.removesuffix(".dist-info").rpartition("-")
        if not separator or normalized_name(metadata_name) != normalized or metadata_version != version:
            raise ValueError("Wheel metadata directory differs from its declared distribution/version")
        filename = path.name.removesuffix(".whl").split("-")
        if path.suffix != ".whl" or len(filename) not in (5, 6) \
                or normalized_name(filename[0]) != normalized or filename[1] != version \
                or filename[-3:] != ["py3", "none", "any"]:
            raise ValueError("Application wheel filename must declare its exact portable release")
        wheel_metadata = BytesParser().parsebytes(files[wheel_path])
        if _one(wheel_metadata, "Root-Is-Purelib").lower() != "true" \
                or _one(wheel_metadata, "Wheel-Version") != "1.0" \
                or wheel_metadata.get_all("Tag") != ["py3-none-any"]:
            raise ValueError("Application layer accepts only pure Python portable wheels")
        records = {}
        for row in csv.reader(io.StringIO(files[record_path].decode("utf-8"))):
            if len(row) != 3 or row[0] in records:
                raise ValueError("Wheel RECORD entries must be unique complete triples")
            safe_path(row[0])
            records[row[0]] = row[1:]
        if set(records) != set(files):
            raise ValueError("Wheel RECORD must own every installed file exactly once")
        for name, content in files.items():
            recorded_hash, recorded_size = records[name]
            if name == record_path:
                if recorded_hash or recorded_size:
                    raise ValueError("Wheel RECORD cannot hash itself")
                continue
            expected = "sha256=" + base64.urlsafe_b64encode(hashlib.sha256(content).digest()).decode().rstrip("=")
            if recorded_hash != expected or recorded_size != str(len(content)):
                raise ValueError("Wheel RECORD hash or size differs from approved member bytes")
        roots = set()
        for name in files:
            first = PurePosixPath(name).parts[0]
            if first == dist_info:
                continue
            root = first.removesuffix(".py")
            if re.fullmatch(r"[A-Za-z_][A-Za-z0-9_]*", root) is None \
                    or root in reserved_roots or root.casefold() in {item.casefold() for item in reserved_roots}:
                raise ValueError("Application import root replaces a platform or standard-library owner")
            if first.endswith(".py"):
                if len(PurePosixPath(name).parts) != 1:
                    raise ValueError("A module cannot also be a package directory")
            elif root + "/__init__.py" not in files:
                raise ValueError("Application import roots require owned regular package origins")
            if root + ".py" in files and root + "/__init__.py" in files:
                raise ValueError("Application import root has overlapping module and package origins")
            roots.add(root)
        if not roots:
            raise ValueError("Application wheel has no verified import roots")
        from agentic_harness.shared.config.canonical import content_digest
        entries = sorted((name, len(content), hashlib.sha256(content).hexdigest())
                         for name, content in files.items() if not name.endswith((
                             ".dist-info/RECORD", ".dist-info/INSTALLER", ".dist-info/REQUESTED",
                             ".dist-info/direct_url.json")))
        return {"distribution": distribution, "version": version,
                "package_artifact_digest": "sha256:" + expected_sha256,
                "tree_digest": content_digest(entries), "import_roots": sorted(roots),
                "requires_dist": metadata.get_all("Requires-Dist", []), "files": files}


def build(wheels, output, receipt, *, platform_site_packages=None):
    """Install exact wheel bytes into python/; never resolve or install dependencies."""
    if not 1 <= len(wheels) <= MAX_WHEELS:
        raise ValueError("Application layer needs one to eight exact wheels")
    output, receipt = Path(output), Path(receipt)
    if output.exists() or receipt.exists() or output == receipt:
        raise ValueError("Layer outputs must be new reviewable artifacts")
    reserved = platform_roots(platform_site_packages)
    inspected = [inspect_wheel(path, expected, reserved_roots=reserved) for path, expected in wheels]
    distributions, roots, combined = set(), set(), {}
    for wheel in inspected:
        normalized = normalized_name(wheel["distribution"])
        selected = {root.casefold() for root in wheel["import_roots"]}
        if normalized in distributions or selected & roots:
            raise ValueError("Application wheels have duplicate distributions or overlapping import roots")
        distributions.add(normalized)
        roots.update(selected)
        for name, payload in wheel["files"].items():
            if name in combined or name.casefold() in {value.casefold() for value in combined}:
                raise ValueError("Application wheels contain overlapping installed paths")
            combined[name] = payload
    if len(combined) > MAX_FILES or sum(len(payload) for payload in combined.values()) > MAX_BYTES:
        raise ValueError("Combined application layer exceeds the portable owner inventory bound")
    output.parent.mkdir(parents=True, exist_ok=True)
    receipt.parent.mkdir(parents=True, exist_ok=True)
    # Fixed timestamps and modes make bytes reproducible. No pip, compileall,
    # import side effects, shell scripts, dependency resolver or network calls.
    with output.open("xb") as stream, zipfile.ZipFile(stream, "w", compression=zipfile.ZIP_DEFLATED, compresslevel=9) as layer:
        for name, payload in sorted(combined.items()):
            member = zipfile.ZipInfo("python/" + name, date_time=(1980, 1, 1, 0, 0, 0))
            member.create_system = 3
            member.external_attr = (stat.S_IFREG | 0o644) << 16
            member.compress_type = zipfile.ZIP_DEFLATED
            layer.writestr(member, payload)
    document = {
        "schema_version": "aigp.application-layer.v1", "runtime": "python3.12", "architecture": "arm64",
        "layer_sha256": hashlib.sha256(output.read_bytes()).hexdigest(),
        "installed_files": len(combined), "installed_bytes": sum(map(len, combined.values())),
        "dependency_installation": "none",
        "distributions": [{key: value for key, value in item.items() if key != "files"} for item in inspected],
    }
    with receipt.open("x") as stream:
        json.dump(document, stream, sort_keys=True, separators=(",", ":"), ensure_ascii=False, allow_nan=False)
        stream.write("\n")
    return document


def main(argv=None):
    parser = argparse.ArgumentParser(description="Build a hash-pinned pure-Python AIGP application layer")
    parser.add_argument("--wheel", type=Path, action="append", required=True)
    parser.add_argument("--sha256", action="append", required=True)
    parser.add_argument("--output", type=Path, required=True)
    parser.add_argument("--receipt", type=Path, required=True)
    parser.add_argument("--platform-site-packages", type=Path)
    args = parser.parse_args(argv)
    if len(args.wheel) != len(args.sha256):
        parser.error("Every --wheel requires the matching positional --sha256")
    result = build(list(zip(args.wheel, args.sha256, strict=True)), args.output, args.receipt,
                   platform_site_packages=args.platform_site_packages)
    print(json.dumps({"layer_sha256": result["layer_sha256"],
                      "distributions": [{key: value for key, value in row.items() if key != "requires_dist"}
                                        for row in result["distributions"]]}, sort_keys=True))


if __name__ == "__main__":
    main()
