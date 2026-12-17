"""Build a complete, reproducible Python 3.12 Linux ARM64 hosting bundle.

The SDK input must match the signed, published canonical release, not workspace sources.
No credential or runtime configuration is included in the web build.
"""
from __future__ import annotations

import argparse
import base64
import csv
import hashlib
import importlib.metadata
import importlib.util
import io
import json
import os
import re
import shlex
import shutil
import struct
import subprocess
import tomllib
import zipfile
from email.parser import BytesParser
from pathlib import Path, PurePosixPath

ROOT = Path(__file__).resolve().parents[4]
SDK_DISTRIBUTIONS = frozenset({"aigp-agentic-harness", "aigp-agentic-harness-delivery", "aigp-agentic-harness-testing"})
SDK_IMPORT_NAMESPACES = frozenset({"agentic_harness", "agentic_harness_delivery", "agentic_harness_testing"})
# hardening.toml sdk_release: "published" needs receipt, attestation and CodeArtifact; demo's
# "signed-candidate" needs only the KMS-signed candidate manifest under the same trust anchor (gap 27).
SDK_RELEASE_SOURCES = frozenset({"published", "signed-candidate"})
SIGNED_MANIFEST = "publication/release-manifest.json"
SIGNED_MANIFEST_SIGNATURE = "publication/release-manifest.signature.json"
# Every path that feeds the three SDK distributions; a candidate built before a change here is stale.
SDK_SOURCE_PATHS = ("sdk", "blueprints/release/version.toml")
CANDIDATE_REBUILD = ("HARNESS_RELEASE_SIGNING_KEY_ARN=<release signing key ARN> uv run --no-sync python -m "
                     "agentic_harness_testing.publication candidate --repository-root .")
SDK_WHEEL_MAX_ENTRIES = 20_000
SDK_WHEEL_MAX_BYTES = 128 * 1024 * 1024
SCHEMA_RUNTIME_FILES = {
    "jsonschema": ("jsonschema/__init__.py", "jsonschema/validators.py", "jsonschema/exceptions.py"),
    "jsonschema-specifications": (
        "jsonschema_specifications/__init__.py",
        "jsonschema_specifications/schemas/draft202012/metaschema.json",
    ),
    "referencing": ("referencing/__init__.py", "referencing/_core.py", "referencing/jsonschema.py"),
    "attrs": ("attr/__init__.py", "attr/_make.py", "attrs/__init__.py"),
    "rpds-py": ("rpds/__init__.py",),
}


def environments_tool():
    """The sibling environments.py (stdlib only): the environment data files."""
    spec = importlib.util.spec_from_file_location("aigp_bundle_environments", Path(__file__).with_name("environments.py"))
    environments = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(environments)
    return environments


def release_anchor(environment: str) -> str:
    """The reviewed trust anchor of ``environment``: ``[release] public_key_spki_sha256`` of its data file, the SPKI
    SHA-256 of the key that signs its SDK releases. Committed, reviewed data, independent of the supplied bundle and
    attestation; a missing or malformed value fails closed."""
    anchor = environments_tool().load(environment).get("release", {}).get("public_key_spki_sha256", "")
    if not isinstance(anchor, str) or not re.fullmatch(r"[0-9a-f]{64}", anchor):
        raise ValueError(f"{environment}.toml [release] public_key_spki_sha256 must be the lower-case hex SPKI SHA-256 "
                         "of the release signing key (docs/user-manual.md step 5.2)")
    return anchor


def trusted_release_key(public_key: Path, anchor: str):
    """Load the supplied key and refuse it unless its SPKI SHA-256 is ``anchor`` (release_anchor)."""
    from cryptography.hazmat.primitives import serialization

    raw = public_key.read_bytes()
    key = serialization.load_pem_public_key(raw) if raw.startswith(b"-----BEGIN") else serialization.load_der_public_key(raw)
    spki = key.public_bytes(serialization.Encoding.DER, serialization.PublicFormat.SubjectPublicKeyInfo)
    if hashlib.sha256(spki).hexdigest() != anchor:
        raise ValueError("SDK signing key differs from the reviewed release trust anchor")
    return key


def verify_signature(key, algorithm: str, signature: bytes, payload: bytes):
    """Verify an SDK release signature with the trusted key; an unsupported key or algorithm fails."""
    from cryptography.hazmat.primitives import hashes
    from cryptography.hazmat.primitives.asymmetric import ec, padding, rsa

    if algorithm == "ECDSA_SHA_256" and isinstance(key, ec.EllipticCurvePublicKey):
        key.verify(signature, payload, ec.ECDSA(hashes.SHA256()))
    elif algorithm == "RSASSA_PSS_SHA_256" and isinstance(key, rsa.RSAPublicKey):
        key.verify(signature, payload, padding.PSS(mgf=padding.MGF1(hashes.SHA256()), salt_length=hashes.SHA256().digest_size), hashes.SHA256())
    else:
        raise ValueError("SDK signature uses an unsupported signing key or algorithm")


def sdk_release_source(root: Path) -> str:
    """The active hardening profile's sdk_release value; an unknown value fails closed.

    A missing hardening file means the production (published) path, as in host.py.
    """
    path = root / "production/hardening.toml"
    if not path.is_file():
        return "published"
    config = tomllib.loads(path.read_text(encoding="utf-8"))
    source = config.get("profiles", {}).get(config.get("mode"), {}).get("platform", {}).get("sdk_release")
    if source not in SDK_RELEASE_SOURCES:
        raise ValueError(f"production/hardening.toml sets sdk_release outside {sorted(SDK_RELEASE_SOURCES)}")
    return source


class StaleSdkCandidate(ValueError):
    """The signed SDK candidate predates an SDK source change at HEAD, so its wheels lack merged SDK code."""


def require_fresh_sdk_candidate(manifest_path: Path, *, root: Path = ROOT, run=None, revision: str = "HEAD") -> str:
    """Refuse a candidate whose recorded source revision differs from ``revision`` (HEAD; the wiring preflight passes
    the deployed artifacts' revision) under SDK_SOURCE_PATHS; returns it."""
    try:
        recorded = json.loads(manifest_path.read_text(encoding="utf-8"))["evidence"]["source_provenance"]["revision"]
    except (OSError, ValueError, KeyError, TypeError) as error:
        raise StaleSdkCandidate(f"No readable SDK candidate source revision in {manifest_path}; rebuild the "
                                f"candidate: {CANDIDATE_REBUILD}") from error
    if not isinstance(recorded, str) or not re.fullmatch(r"[0-9a-f]{40}", recorded):
        raise StaleSdkCandidate(f"SDK candidate records no exact source revision; rebuild the candidate: {CANDIDATE_REBUILD}")
    result = (run or subprocess.run)(["git", "diff", "--quiet", recorded, revision, "--", *SDK_SOURCE_PATHS], cwd=root, check=False)
    if result.returncode == 1:
        raise StaleSdkCandidate(f"SDK candidate was built from {recorded[:12]}, and {' or '.join(SDK_SOURCE_PATHS)} "
                                f"changed since then; rebuild the candidate: {CANDIDATE_REBUILD}, then rebuild the bundle")
    if result.returncode != 0:
        raise StaleSdkCandidate(f"Cannot compare SDK candidate revision {recorded[:12]} with HEAD (git diff exit "
                                f"{result.returncode}; fetch it or rebuild the candidate: {CANDIDATE_REBUILD})")
    return recorded


def verified_signed_candidate(root: Path, bundle: Path, public_key: Path, *, anchor: str):
    """Demo SDK input: the KMS-signed candidate manifest, without receipt, attestation or CodeArtifact."""
    key = trusted_release_key(public_key, anchor)
    manifest_bytes = (bundle / SIGNED_MANIFEST).read_bytes()
    envelope = json.loads((bundle / SIGNED_MANIFEST_SIGNATURE).read_text(encoding="utf-8"))
    if envelope.get("payload_sha256") != hashlib.sha256(manifest_bytes).hexdigest():
        raise ValueError("SDK signature covers a different candidate manifest")
    verify_signature(key, envelope.get("algorithm"), base64.b64decode(envelope["signature_b64"], validate=True), manifest_bytes)
    manifest = json.loads(manifest_bytes)
    version = tomllib.loads((root / "blueprints/release/version.toml").read_text())["version"]
    provenance = manifest.get("evidence", {}).get("source_provenance", {})
    if manifest.get("release_version") != version or provenance.get("clean") is not True or not re.fullmatch(r"[0-9a-f]{40}", str(provenance.get("revision"))):
        raise ValueError("SDK candidate is not a clean signed build of the canonical version")
    wheels = {item["filename"]: item["sha256"] for item in manifest.get("artifacts", []) if item.get("kind") == "wheel"}
    if ({item["distribution"] for item in manifest["artifacts"] if item.get("kind") == "wheel"} != SDK_DISTRIBUTIONS
            or len(wheels) != 3 or any(not filename.endswith(f"-{version}-py3-none-any.whl") for filename in wheels)):
        raise ValueError("SDK candidate must contain the three exact-version portable wheels")
    return version, wheels, manifest, envelope


def verified_release(root: Path, public_key: Path, *, anchor: str):
    """Validate the canonical SDK release receipt and its signed attestation; return receipt, attestation, wheels."""
    from agentic_harness_testing.publication.attestations import (
        validate_consumer_release_attestation,
    )
    from agentic_harness_testing.publication.receipts import validate_release_receipt

    version = tomllib.loads((root / "blueprints/release/version.toml").read_text())["version"]
    receipt = validate_release_receipt(root / f"blueprints/release/releases/{version}.json")
    attestation = validate_consumer_release_attestation(root / f"blueprints/release/attestations/{version}.json")
    key = trusted_release_key(public_key, anchor)
    if attestation.public_key_spki_sha256 != anchor:
        raise ValueError("SDK signing key differs from the reviewed release trust anchor")
    for payload, signature in ((attestation.manifest_bytes, attestation.signature), (attestation.release_binding_bytes, attestation.release_binding_signature)):
        verify_signature(key, signature.algorithm, signature.bytes(), payload)
    receipt_packages = {item.name: item for item in receipt.packages}
    attested_packages = {item.name: item for item in attestation.packages}
    if receipt.release_version != version or attestation.release_version != version or receipt_packages != attested_packages or set(receipt_packages) != SDK_DISTRIBUTIONS:
        raise ValueError("SDK receipt, attestation, and canonical release differ")
    chain = receipt.supply_chain
    evidence = attestation.manifest["evidence"]
    if (receipt.published_at != attestation.published_at
            or chain.manifest_sha256 != hashlib.sha256(attestation.manifest_bytes).hexdigest()
            or chain.source_repository != attestation.release_binding["source_repository"]
            or chain.source_revision != attestation.release_binding["source_revision"]
            or chain.hashes_sha256 != evidence["hashes_sha256"]
            or chain.sbom_sha256 != evidence["sbom_sha256"]
            or chain.signature_algorithm != attestation.signature.algorithm):
        raise ValueError("SDK receipt differs from signed source or manifest evidence")
    wheels = {filename: expected for item in receipt.packages for filename, expected in item.assets.items() if filename.endswith(".whl")}
    if len(wheels) != 3 or any(not filename.endswith(f"-{version}-py3-none-any.whl") for filename in wheels):
        raise ValueError("SDK receipt must contain the three exact-version portable wheels")
    return receipt, attestation, wheels


def release_wheels(root: Path, public_key: Path, sdk_bundle: Path | None = None, *, anchor: str):
    """Return the SDK version and wheel hashes from the active release source (signed candidate or release)."""
    if sdk_release_source(root) == "signed-candidate":
        version, wheels, _, _ = verified_signed_candidate(root, sdk_bundle, public_key, anchor=anchor)
        return version, wheels
    receipt, _, wheels = verified_release(root, public_key, anchor=anchor)
    return receipt.release_version, wheels


def digest(path):
    """Return the SHA-256 hex digest of a file."""
    return hashlib.sha256(path.read_bytes()).hexdigest()


def record_hash(content: bytes) -> str:
    """Return a wheel RECORD-style hash (urlsafe base64 SHA-256, no padding)."""
    encoded = base64.urlsafe_b64encode(hashlib.sha256(content).digest()).rstrip(b"=")
    return "sha256=" + encoded.decode("ascii")


def portable_python_script(content: bytes) -> bytes | None:
    """Preserve the Python body while normalizing recognized installer headers."""
    lines = content.splitlines(keepends=True)
    if not lines:
        return None
    header = lines[0].rstrip(b"\r\n")
    if header == b"#!/usr/bin/env python3.12":
        return content
    interpreter = rb"python(?:[0-9]+(?:\.[0-9]+)*)?"
    if re.fullmatch(rb"#!/[^\r\n]*?/" + interpreter, header):
        body = b"".join(lines[1:])
    elif (header == b"#!/bin/sh" and len(lines) >= 3
          and lines[1].startswith(b"'''exec' ")):
        if lines[2].rstrip(b"\r\n") != b"' '''":
            raise ValueError("Unrecognized Python launcher wrapper")
        try:
            command = shlex.split(lines[1][len(b"'''exec' "):].decode("utf-8"))
        except (UnicodeDecodeError, ValueError) as error:
            raise ValueError("Unrecognized Python launcher wrapper") from error
        if (len(command) != 3 or command[1:] != ["$0", "$@"]
                or not command[0].startswith("/")
                or not re.fullmatch(interpreter, command[0].rsplit("/", 1)[-1].encode())):
            raise ValueError("Unrecognized Python launcher wrapper")
        body = b"".join(lines[3:])
    else:
        if header.startswith(b"#!") and b"python" in header:
            raise ValueError("Unrecognized Python script header")
        return None
    return b"#!/usr/bin/env python3.12\n" + body


def installed_files(target: Path) -> list[Path]:
    """Reject links and special entries before reading or changing installation files."""
    if target.is_symlink() or not target.is_dir():
        raise ValueError("Installation target must be a regular directory")
    files = []
    for path in sorted(target.rglob("*")):
        if path.is_symlink():
            raise ValueError("Installed entry cannot be a symbolic link")
        if path.is_dir():
            continue
        if not path.is_file():
            raise ValueError("Installed entry must be a regular file")
        files.append(path)
    return files


def normalize_installer_artifacts(target: Path, local_wheels: tuple[Path, ...] = ()) -> dict:
    """Validate ownership before changing generated scripts or local origin metadata."""
    installed_files(target)
    target = target.resolve()
    replacements, scripts, removals = {}, [], set()
    for path in sorted((target / "bin").rglob("*")):
        if path.is_symlink():
            raise ValueError("Installed command cannot be a symbolic link")
        if not path.is_file():
            continue
        original = path.read_bytes()
        portable = portable_python_script(original)
        if portable is None:
            if path.suffix == ".py":
                raise ValueError("Unrecognized Python script header")
            continue
        name = path.relative_to(target).as_posix()
        replacements[name] = (original, portable)
        scripts.append(name)
    for wheel in local_wheels:
        with zipfile.ZipFile(wheel) as archive:
            metadata = [name for name in archive.namelist() if name.endswith(".dist-info/METADATA")]
            if len(metadata) != 1:
                raise ValueError("Local wheel requires one distribution metadata record")
            origin = metadata[0].removesuffix("METADATA") + "direct_url.json"
            cache = metadata[0].removesuffix("METADATA") + "uv_cache.json"
            if origin in archive.namelist() or cache in archive.namelist():
                raise ValueError("Local origin metadata must be generated by installation")
        path = target / origin
        if path.is_symlink() or not path.is_file():
            raise ValueError("Local wheel requires its generated origin metadata")
        original = path.read_bytes()
        if len(original) > 8192:
            raise ValueError("Local wheel origin metadata exceeds hosting limits")
        document = json.loads(original)
        if (set(document) != {"url", "archive_info"}
                or document["url"] != wheel.resolve().as_uri()
                or document["archive_info"] != {}):
            raise ValueError("Local wheel origin differs from the exact selected input")
        if origin in replacements:
            raise ValueError("Local wheel origin has duplicate ownership")
        replacements[origin] = (original, None)
        removals.add(origin)
        cache_path = target / cache
        if cache_path.is_symlink():
            raise ValueError("Installed cache metadata cannot be a symbolic link")
        if cache_path.exists():
            if not cache_path.is_file():
                raise ValueError("Installed cache metadata must be a regular file")
            replacements[cache] = (cache_path.read_bytes(), None)
            removals.add(cache)
    owners = dict.fromkeys(replacements, 0)
    records, recorded_paths = {}, set()
    for record in sorted(target.glob("*.dist-info/RECORD")):
        if record.is_symlink():
            raise ValueError("Installed distribution RECORD cannot be a symbolic link")
        with record.open(encoding="utf-8", newline="") as stream:
            rows = list(csv.reader(stream))
        retained, changed, seen = [], False, set()
        for row in rows:
            if len(row) != 3:
                raise ValueError("Malformed installed distribution RECORD")
            if row[0] in seen:
                raise ValueError("Installed RECORD contains a duplicate path")
            seen.add(row[0])
            relative = PurePosixPath(row[0])
            if (relative.is_absolute() or not relative.parts or ".." in relative.parts
                    or "\\" in row[0] or ":" in row[0] or "\0" in row[0]
                    or relative.as_posix() != row[0]):
                raise ValueError("Installed RECORD contains an unsafe path")
            if row[0] in recorded_paths:
                raise ValueError("Installed file must have exactly one distribution owner")
            recorded_paths.add(row[0])
            path = target / row[0]
            if (path.is_symlink() or not path.is_file()
                    or not path.resolve().is_relative_to(target)):
                raise ValueError("Installed RECORD refers to an absent or unsafe file")
            if row[1] or row[2]:
                content = path.read_bytes()
                if row[1:] != [record_hash(content), str(len(content))]:
                    raise ValueError("Installed file differs from its RECORD")
            elif path != record:
                raise ValueError("Only the owning RECORD may omit its hash and size")
            if row[0] not in replacements:
                retained.append(row)
                continue
            original, portable = replacements[row[0]]
            if row[1:] != [record_hash(original), str(len(original))]:
                raise ValueError("Installed generated artifact differs from its RECORD")
            owners[row[0]] += 1
            if portable is None:
                changed = True
                continue
            if original != portable:
                row[1:] = [record_hash(portable), str(len(portable))]
                changed = True
            retained.append(row)
        if record.relative_to(target).as_posix() not in seen:
            raise ValueError("Installed RECORD must include its own entry")
        if changed:
            output = io.StringIO(newline="")
            csv.writer(output, lineterminator="\n").writerows(retained)
            records[record] = output.getvalue().encode("utf-8")
    if any(count != 1 for count in owners.values()):
        raise ValueError("Generated artifact must have exactly one distribution owner")
    # Validate every selected header, original hash and owner before mutation.
    for name, (original, portable) in replacements.items():
        if portable is None:
            (target / name).unlink()
        elif original != portable:
            (target / name).write_bytes(portable)
    for record, content in records.items():
        record.write_bytes(content)
    return {"portable_python_scripts": sorted(scripts),
            "removed_local_installer_metadata": sorted(removals)}


def console_api_version(root: Path) -> str:
    """The API project has its own version, independent of the SDK release."""
    from packaging.version import Version

    project = tomllib.loads((root / "apps/console/api/pyproject.toml").read_text())["project"]
    version = project.get("version")
    if (project.get("name") != "aigp-console-api" or not isinstance(version, str)
            or "version" in project.get("dynamic", ()) or str(Version(version)) != version):
        raise ValueError("Console API project must declare its exact static version")
    return version


def verify_wheel_identity(path: Path, *, name: str, version: str):
    """Match the actual wheel filename and metadata to the selected source."""
    from packaging.utils import canonicalize_name, parse_wheel_filename
    from packaging.version import Version

    distribution, wheel_version, _, _ = parse_wheel_filename(path.name)
    if distribution != canonicalize_name(name) or wheel_version != Version(version):
        raise ValueError("Built wheel filename differs from its selected distribution or version")
    with zipfile.ZipFile(path) as wheel:
        entries = wheel.infolist()
        if len(entries) > SDK_WHEEL_MAX_ENTRIES or sum(item.file_size for item in entries) > SDK_WHEEL_MAX_BYTES:
            raise ValueError("Built wheel inventory exceeds hosting limits")
        records = [item for item in entries if item.filename.endswith(".dist-info/METADATA")]
        if len(records) != 1:
            raise ValueError("Built wheel must declare one distribution metadata record")
        metadata = BytesParser().parsebytes(wheel.read(records[0]))
        names = metadata.get_all("Name", [])
        versions = metadata.get_all("Version", [])
        if (len(names) != 1 or canonicalize_name(names[0]) != canonicalize_name(name)
                or versions != [version]):
            raise ValueError("Built wheel metadata differs from its selected distribution or version")


def select_console_wheel(directory: Path, version: str) -> Path:
    """Return the single Console API wheel in a directory, checked for the exact version."""
    wheels = sorted(directory.glob("*.whl"))
    if len(wheels) != 1:
        raise ValueError("Hosting must build one exact-version Console API wheel")
    verify_wheel_identity(wheels[0], name="aigp-console-api", version=version)
    return wheels[0]


def exact_requirements(source: Path, *, sdk_bundle: Path, sdk_wheels: dict[str, str], console_wheel: Path, output: Path):
    """Bind direct wheel locations so an index cannot substitute the reviewed SDK."""
    locations = {}
    extras = {}
    for filename, expected in sdk_wheels.items():
        path = sdk_bundle / filename
        if digest(path) != expected:
            raise ValueError("SDK wheel changed while resolving hosting dependencies")
        name = filename.split("-")[0].replace("_", "-")
        locations[name] = path.resolve().as_uri()
        with zipfile.ZipFile(path) as wheel:
            metadata = [entry for entry in wheel.namelist() if entry.endswith(".dist-info/METADATA")]
            if len(metadata) != 1:
                raise ValueError("Reviewed wheel must declare one distribution metadata record")
            extras[name] = set(BytesParser().parsebytes(wheel.read(metadata[0])).get_all("Provides-Extra", []))
    if set(locations) != SDK_DISTRIBUTIONS:
        raise ValueError("The reviewed SDK wheel set is incomplete")
    locations["aigp-console-api"] = console_wheel.resolve().as_uri()
    with zipfile.ZipFile(console_wheel) as wheel:
        metadata = [entry for entry in wheel.namelist() if entry.endswith(".dist-info/METADATA")]
        if len(metadata) != 1:
            raise ValueError("Console wheel must declare one distribution metadata record")
        extras["aigp-console-api"] = set(BytesParser().parsebytes(wheel.read(metadata[0])).get_all("Provides-Extra", []))
    lines = []
    seen = set()
    for line in source.read_text().splitlines():
        name = line.split("==")[0].strip()
        distribution = name.partition("[")[0]
        if distribution in locations:
            if distribution in seen:
                raise ValueError("Hosting requirements cannot duplicate a first-party distribution")
            requested = set(name.partition("[")[2].removesuffix("]").split(",")) if "[" in name else set()
            if requested - extras[distribution]:
                raise ValueError("Hosting requirement requests an undeclared first-party extra")
            lines.append(f"{name} @ {locations[distribution]}")
            seen.add(distribution)
        else:
            lines.append(line)
    if seen != set(locations):
        raise ValueError("Hosting requirements must pin every first-party input wheel")
    output.write_text("\n".join(lines) + "\n")


def verify_installed_sdk(target: Path, sdk_bundle: Path, sdk_wheels: dict[str, str]):
    """Verify exact SDK bytes and reject additions to its import namespaces."""
    expected_sources = {}
    namespaces = set()
    expected_directories = set()
    total_entries = 0
    total_bytes = 0
    resolved_target = target.resolve()
    for filename, expected in sdk_wheels.items():
        path = sdk_bundle / filename
        if digest(path) != expected:
            raise ValueError("SDK wheel changed during hosting installation")
        with zipfile.ZipFile(path) as wheel:
            for info in wheel.infolist():
                total_entries += 1
                total_bytes += info.file_size
                if total_entries > SDK_WHEEL_MAX_ENTRIES or total_bytes > SDK_WHEEL_MAX_BYTES:
                    raise ValueError("Published SDK wheel inventory exceeds hosting limits")
                relative = PurePosixPath(info.filename)
                if (relative.is_absolute() or ".." in relative.parts or "\\" in info.filename
                        or not relative.parts or ":" in info.filename):
                    raise ValueError("Published SDK wheel contains an unsafe installation path")
                # Installer metadata is generated locally; all SDK source/schema
                # files and immutable distribution metadata must remain exact.
                # Only RECORD is modified by installation. INSTALLER, REQUESTED,
                # direct_url.json and uv_cache.json are newly generated metadata;
                # they live outside the protected import namespaces.
                if info.is_dir() or info.filename.endswith(".dist-info/RECORD"):
                    continue
                installed = target / info.filename
                if not installed.resolve().is_relative_to(resolved_target):
                    raise ValueError("Installed SDK source escapes the hosting target")
                content = wheel.read(info)
                if installed.is_symlink() or not installed.is_file() or installed.read_bytes() != content:
                    raise ValueError("Installed SDK bytes differ from the signed published wheel")
                top_level = info.filename.split("/", 1)[0]
                if not top_level.endswith(".dist-info"):
                    if top_level not in SDK_IMPORT_NAMESPACES:
                        raise ValueError("Published SDK wheel contains an unexpected import namespace")
                    if info.filename in expected_sources:
                        raise ValueError("Published SDK wheels collide in the installed namespace")
                    expected_sources[info.filename] = content
                    namespaces.add(top_level)
                    expected_directories.update(str(parent) for parent in relative.parents if str(parent) != ".")
    if namespaces != SDK_IMPORT_NAMESPACES:
        raise ValueError("The reviewed SDK import namespace inventory is incomplete")
    observed = set()
    observed_entries = 0
    for namespace in namespaces:
        root = target / namespace
        if root.is_symlink() or not root.is_dir():
            raise ValueError("Installed SDK namespace is not a regular package directory")
        # Adjacent modules/extensions are also outside the published package
        # inventory; no dependency may add a competing SDK import target.
        if any(path != root and path.name.startswith(namespace + ".") for path in target.iterdir()):
            raise ValueError("Installed SDK namespace contains an unreviewed import target")
        for directory, directories, filenames in os.walk(root, followlinks=False):
            for name in (*directories, *filenames):
                observed_entries += 1
                if observed_entries > len(expected_sources) + len(expected_directories):
                    raise ValueError("Installed SDK namespace exceeds its published inventory")
                path = Path(directory) / name
                relative = path.relative_to(target).as_posix()
                if path.is_symlink() or not path.resolve().is_relative_to(resolved_target):
                    raise ValueError("Installed SDK namespace contains a symbolic link or escaped path")
                if path.is_file():
                    observed.add(relative)
                elif not path.is_dir() or relative not in expected_directories:
                    # Installation deliberately does not request bytecode
                    # compilation: no cache file or extra directory is needed.
                    raise ValueError("Installed SDK namespace contains an unreviewed directory or non-regular entry")
    if observed != set(expected_sources):
        raise ValueError("Installed SDK namespace differs from the signed published inventory")


def verify_native_architecture(target: Path):
    """Inspect target extensions without importing Linux code on the build host."""
    native = []
    for path in target.rglob("*.so"):
        header = path.read_bytes()[:20]
        if (path.is_symlink() or len(header) != 20 or header[:6] != b"\x7fELF\x02\x01"
                or struct.unpack("<H", header[18:20])[0] != 183):
            raise ValueError(f"Lambda dependency is not Linux ARM64: {path.name}")
        native.append(str(path.relative_to(target)))
    return sorted(native)


def verify_runtime_schema_dependencies(target: Path, console_wheel: Path):
    """Verify the built wheel's contract and actual target-only dependency closure."""
    from packaging.markers import default_environment
    from packaging.requirements import Requirement
    from packaging.utils import canonicalize_name

    with zipfile.ZipFile(console_wheel) as wheel:
        metadata = [name for name in wheel.namelist() if name.endswith(".dist-info/METADATA")]
        if len(metadata) != 1:
            raise ValueError("Console wheel must declare one runtime metadata record")
        direct = [Requirement(value) for value in BytesParser().parsebytes(
            wheel.read(metadata[0])).get_all("Requires-Dist", [])]
    schema_requirements = [value for value in direct if canonicalize_name(value.name) == "jsonschema"]
    if (len(schema_requirements) != 1 or str(schema_requirements[0].specifier) != "==4.26.0"
            or schema_requirements[0].marker is not None or schema_requirements[0].url is not None):
        raise ValueError("Console wheel must declare jsonschema==4.26.0 as a base runtime dependency")
    installed = {}
    for distribution in importlib.metadata.distributions(path=[str(target)]):
        name = canonicalize_name(distribution.metadata.get("Name", ""))
        if not name or name in installed:
            raise ValueError("Lambda target has missing or duplicate distribution metadata")
        installed[name] = distribution
    environment = default_environment()
    environment.update(python_version="3.12", python_full_version="3.12.0",
                       implementation_version="3.12.0", implementation_name="cpython",
                       platform_python_implementation="CPython", sys_platform="linux",
                       platform_system="Linux", platform_machine="aarch64", os_name="posix", extra="")
    pending = schema_requirements[:]
    verified = {}
    while pending:
        requirement = pending.pop()
        if requirement.marker is not None and not requirement.marker.evaluate(environment):
            continue
        name = canonicalize_name(requirement.name)
        distribution = installed.get(name)
        if (requirement.url is not None or distribution is None
                or not requirement.specifier.contains(distribution.version, prereleases=True)):
            raise ValueError(f"Lambda schema runtime dependency is absent or incompatible: {name}")
        if name in verified:
            continue
        if not distribution.files:
            raise ValueError(f"Lambda schema runtime dependency has no file inventory: {name}")
        verified[name] = {"name": name, "version": distribution.version,
                          "requires_dist": distribution.requires or []}
        pending.extend(Requirement(value) for value in distribution.requires or [])
    if not SCHEMA_RUNTIME_FILES.keys() <= verified.keys():
        raise ValueError("Lambda schema runtime metadata omits a mandatory validator dependency")
    resolved = target.resolve()
    for name in verified:
        required = SCHEMA_RUNTIME_FILES.get(name, ())
        distribution = installed[name]
        inventory = {str(value): value for value in distribution.files or ()}
        roots = {PurePosixPath(value).parts[0] for value in required}
        if not roots:
            roots = {PurePosixPath(value).parts[0] for value in inventory
                     if PurePosixPath(value).suffix in {".py", ".so"}
                     and PurePosixPath(value).parts[0] not in {"..", "bin"}
                     and not PurePosixPath(value).parts[0].endswith(".dist-info")}
        if not roots:
            raise ValueError(f"Lambda schema runtime dependency has no import inventory: {name}")
        if not set(required) <= inventory.keys():
            raise ValueError(f"Lambda schema runtime file inventory is incomplete: {name}")
        for filename, value in inventory.items():
            relative = PurePosixPath(filename)
            if not relative.parts or relative.parts[0] not in roots:
                continue
            path = target / filename
            if (path.is_symlink() or not path.is_file()
                    or not path.resolve().is_relative_to(resolved)):
                raise ValueError(f"Lambda schema runtime file is absent or unsafe: {filename}")
            if value.hash is not None:
                actual = base64.urlsafe_b64encode(hashlib.sha256(path.read_bytes()).digest()).decode().rstrip("=")
                if value.hash.mode != "sha256" or actual != value.hash.value:
                    raise ValueError(f"Lambda schema runtime file differs from its inventory: {filename}")
    native = verify_native_architecture(target)
    rpds_extensions = [name for name in native if PurePosixPath(name).parts[0] == "rpds"]
    if (len(rpds_extensions) != 1 or not rpds_extensions[0].endswith(
            (".cpython-312-aarch64-linux-gnu.so", ".abi3.so"))):
        raise ValueError("Lambda schema runtime requires exactly one packaged ARM64 rpds extension")
    return {"console_requirement": str(schema_requirements[0]),
            "distributions": [verified[name] for name in sorted(verified)],
            "rpds_native_extension": rpds_extensions[0]}


def run(*args, cwd=ROOT):
    """Run a command and raise if it fails."""
    subprocess.run(args, cwd=cwd, check=True)


def build_web(output: Path):
    """Build the Console web app with npm and copy its assets into the bundle output."""
    run('npm', 'ci', cwd=ROOT / 'apps/console/web')
    run('npm', 'run', 'build', cwd=ROOT / 'apps/console/web')
    web = output / 'web'
    if web.exists():
        shutil.rmtree(web)
    shutil.copytree(ROOT / 'apps/console/web/dist', web)
    for path in web.rglob('*.map'):
        path.unlink()
    return {str(path.relative_to(web)): digest(path) for path in sorted(web.rglob('*')) if path.is_file()}


def revision():
    """Return the HEAD commit, refusing a checkout with uncommitted changes."""
    if subprocess.check_output(['git', 'status', '--porcelain'], cwd=ROOT, text=True).strip():
        raise ValueError('Build from a clean committed checkout')
    return subprocess.check_output(['git', 'rev-parse', 'HEAD'], cwd=ROOT, text=True).strip()


def kit_revisions(root: Path = ROOT) -> dict[str, str | None]:
    """T8.6: the commit of each [[use_cases]] kit checkout of every environment data file this build read, by use case
    (None: no checkout). A record next to source_revision, not a pin: the live runner doctor checks the kit by its values."""
    spec = importlib.util.spec_from_file_location("aigp_bundle_use_cases", Path(__file__).with_name("use_cases.py"))
    use_cases = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(use_cases)
    environments = environments_tool()
    records = [item for name, path in environments.known().items() for item in use_cases.records(
        environments.load(name, root / "apps/console/infra/config" / path.name))]
    found = {}
    for item in records:
        head = subprocess.run(['git', 'rev-parse', 'HEAD'], cwd=root / item.checkout(), capture_output=True, text=True,
                              check=False) if (root / item.checkout()).is_dir() else None
        found[item.id] = head.stdout.strip() if head and head.returncode == 0 else None
    return found


# T1.2, the one freshness rule (host.py, live_runner.py and --web-only call stale_components): each bundle component
# and the repository paths it is built from. A commit that changes none of a component's paths leaves it fresh.
WEB_SOURCE_PATHS = ("apps/console/web",)
CONSOLE_API_PROJECT = "apps/console/api"
LAMBDA_REQUIREMENTS = "apps/console/infra/requirements.lambda.in"


def wheel_source_paths(project: str, root: Path = ROOT) -> tuple[tuple[str, ...], tuple[str, ...]]:
    """What ``uv build`` makes the wheel of ``project`` from, by its pyproject.toml: (the metadata files: pyproject,
    readme, license files; the package directories). Its tests and other files are not in the wheel."""
    pyproject = tomllib.loads((root / project / "pyproject.toml").read_text())
    readme = pyproject["project"].get("readme")
    metadata = ("pyproject.toml", *([readme] if isinstance(readme, str) else []),
                *pyproject["project"].get("license-files", ()))
    packages = pyproject["tool"]["hatch"]["build"]["targets"]["wheel"]["packages"]
    return tuple(f"{project}/{name}" for name in metadata), tuple(f"{project}/{name}" for name in packages)


def component_source_paths() -> dict[str, tuple[str, ...]]:
    """The web assets, the Console Lambda, and each component artifact (DR24 A6), by the files build() reads: the
    Console wheel's sources (wheel_source_paths), the requirements, the files copied into the package and the SDK.
    A component artifact has the same inputs, its handlers' module closure (their modules and data files) in place
    of the whole package."""
    src = ROOT / "apps/console/api/src"
    metadata, packages = wheel_source_paths(CONSOLE_API_PROJECT)
    copied = (CREATE_TIME_ONLY_SOURCE, KIT_GUARD_SOURCE, TAG_POLICY_SOURCE, MODEL_LIMITS_SOURCE, HARDENING_SOURCE)
    shared = (*metadata, LAMBDA_REQUIREMENTS, *(path.relative_to(ROOT).as_posix() for path in copied),
              *SDK_SOURCE_PATHS)
    return {"web": WEB_SOURCE_PATHS, "console-lambda": shared + packages,
            **{name: shared + tuple(sorted({f":(glob){path.parent.relative_to(ROOT).as_posix()}/*"
                                            for path in module_closure(src, handlers).values()}))
               for name, handlers in COMPONENT_ARTIFACTS.items()}}


def changed_paths(built, paths, *, root: Path = ROOT, revision: str = "HEAD", run=None) -> list[str] | None:
    """The files under ``paths`` that differ between ``built`` and ``revision``; None when git cannot compare them."""
    if not isinstance(built, str) or not re.fullmatch(r"[0-9a-f]{40}", built):
        return None
    if built == revision:
        return []
    result = (run or subprocess.run)(["git", "diff", "--name-only", built, revision, "--", *paths], cwd=root,
                                     capture_output=True, text=True, check=False)
    return result.stdout.split() if result.returncode == 0 else None


def assistant_pack_digest(root: Path) -> str | None:
    """The digest of the docs pack the checkout at ``root`` gives (the Console Lambda ships it); None if it fails."""
    try:
        from aigp_console_api.aigp_agents import knowledge

        return knowledge.build_pack(root)["digest"]
    except Exception:  # noqa: BLE001 - no pack, no match: the Console Lambda counts as stale (fail closed)
        return None


def stale_component(name: str, built, *, root: Path = ROOT, revision: str = "HEAD", run=None) -> str | None:
    """Why component ``name`` built from ``built`` is stale at ``revision`` (its own sources only); None: fresh."""
    changed = changed_paths(built, component_source_paths()[name], root=root, revision=revision, run=run)
    if changed is None:
        return f"cannot compare its build revision {str(built)[:12]} with {revision[:12]}"
    if changed:
        return f"{', '.join(changed[:3])}{' and more' if len(changed) > 3 else ''} changed since {built[:12]}"
    return None


def stale_components(manifest: dict, *, root: Path = ROOT, revision: str = "HEAD", run=None) -> dict[str, str]:
    """Each component of ``manifest`` (bundle.json) stale at ``revision``, with the reason; empty: all are fresh.

    Stale: a file it is built from changed since the revision it was built from (web assets: source_revision, the
    Lambdas: backend_source_revision after --web-only), or git cannot compare them (fail closed). The Console
    Lambda is also stale when its docs pack differs; the pack is read from the working tree, so callers refuse a
    dirty checkout first."""
    backend = manifest.get("backend_source_revision", manifest.get("source_revision"))
    stale = {}
    for name in component_source_paths():
        built = manifest.get("source_revision") if name == "web" else backend
        why = stale_component(name, built, root=root, revision=revision, run=run)
        if why:
            stale[name] = why
    pack = None if "console-lambda" in stale else assistant_pack_digest(root)
    if "console-lambda" not in stale and (pack is None or pack != manifest.get("assistant_pack_digest")):
        stale["console-lambda"] = "its assistant docs pack differs from the checkout's"
    return stale


def _route_literals(text: str):
    """Each "/v1/..." string or template literal in ``text`` as path segments: a ${...} after "/" is one segment
    (None), any other ${...} or "?" ends the path (a query or a concatenated suffix)."""
    for match in re.finditer(r"[`\"'](?=/v1/)", text):
        quote, index, path, depth = match.group(), match.end(), "", 0
        while index < len(text):
            char = text[index]
            if depth == 0 and (char == quote or char == "?"):
                break
            if text.startswith("${", index):
                if depth == 0 and not path.endswith("/"):
                    break
                if depth == 0:
                    path += "\0"
                depth += 1
                index += 1
            elif depth and char == "}":
                depth -= 1
            elif depth == 0:
                path += char
            index += 1
        yield [None if part == "\0" else part for part in path.rstrip("/").split("/")[1:]]


def web_contract_gaps(root: Path = ROOT, document: dict | None = None) -> list[str]:
    """T1.7: each /v1 route a screen (apps/console/web/src) calls that no path of the API contract starts with; empty:
    none. ``document``: the API's OpenAPI document, by default the committed apps/console/api/openapi.json, which
    test_console_api keeps equal to the API's (the deployed API's once --web-only passed: the backend is unchanged).
    Fields need no check here: tsc (npm run build) checks the screens against contracts.generated.ts, which
    test_wire_journeys keeps equal to the API's types.
    shortcut: routes are matched by literal prefix, so a route built from variables only is not checked."""
    if document is None:
        document = json.loads((root / CONSOLE_API_PROJECT / "openapi.json").read_text())
    declared = [path.split("/")[1:] for path in document["paths"]]

    def served(segments):
        return any(len(segments) <= len(path) and all(
            part is None or part == have or have.startswith("{") for part, have in zip(segments, path, strict=False))
            for path in declared)

    return sorted({f"{path.relative_to(root)} calls /{'/'.join(part or '{}' for part in segments)}"
                   for path in (root / "apps/console/web/src").rglob("*.ts*") if ".test." not in path.name
                   for segments in _route_literals(path.read_text()) if not served(segments)})


def web_only(output: Path):
    """Rebuild only the web assets of an existing bundle; refuse if any backend component is stale."""
    manifest = json.loads((output / 'bundle.json').read_text())
    current = revision()
    backend = {name: why for name, why in stale_components(manifest, revision=current).items() if name != 'web'}
    if backend:
        raise ValueError(f'Backend changed ({"; ".join(f"{name}: {why}" for name, why in backend.items())}); '
                         'build and review the full hosting bundle')
    if digest(output / 'console-lambda.zip') != manifest['lambda_sha256']:
        raise ValueError('Existing Lambda bundle changed')
    manifest['backend_source_revision'] = manifest.get('backend_source_revision', manifest['source_revision'])
    manifest['source_revision'] = current
    manifest['kit_revisions'] = kit_revisions()
    manifest['web_assets'] = build_web(output)
    (output / 'bundle.json').write_text(json.dumps(manifest, indent=2) + '\n')


# The hook-up flow's create-time-only list (F1.2), shipped where hookup_flow.CREATE_TIME_ONLY_FILE looks in Lambda.
CREATE_TIME_ONLY_SOURCE = ROOT / "apps/console/infra/create-time-only.yaml"
CREATE_TIME_ONLY_TARGET = PurePosixPath("aigp_console_api/onboarding/create-time-only.yaml")


# The one kit guard file (AIGP owns it), shipped where hookup_flow.KIT_GUARD_FILE looks in Lambda.
KIT_GUARD_SOURCE = ROOT / "apps/console/infra/guard/use-case-dedicated-services.guard"
KIT_GUARD_TARGET = PurePosixPath("aigp_console_api/onboarding/use-case-dedicated-services.guard")
# The tag policy, shipped where hookup_flow.TAG_POLICY_FILE looks in Lambda (the stage stacks' Tags).
TAG_POLICY_SOURCE = ROOT / "apps/console/infra/guard/tag-policy.json"
TAG_POLICY_TARGET = PurePosixPath("aigp_console_api/onboarding/tag-policy.json")


# The per-model limits, shipped where catalog_validation.MODEL_LIMITS_FILE looks in Lambda (DR32 at activation).
MODEL_LIMITS_SOURCE = ROOT / "apps/console/infra/config/model-limits.yaml"
MODEL_LIMITS_TARGET = PurePosixPath("aigp_console_api/model-limits.yaml")
# The single-owner registry, shipped where value_owner_routes.VALUE_OWNERS_FILE looks in Lambda (T9.10 owner badges).
VALUE_OWNERS_SOURCE = ROOT / "apps/console/infra/config/value-owners.yaml"
VALUE_OWNERS_TARGET = PurePosixPath("aigp_console_api/value-owners.yaml")


def add_create_time_only(target: Path, source: Path = CREATE_TIME_ONLY_SOURCE, guard: Path = KIT_GUARD_SOURCE,
                         tags: Path = TAG_POLICY_SOURCE, limits: Path = MODEL_LIMITS_SOURCE,
                         owners: Path = VALUE_OWNERS_SOURCE):
    """Copy the list, the kit guard, the tag policy, the model limits and value-owners.yaml into the installed console package; a missing
    package or file fails the build."""
    destination = target / CREATE_TIME_ONLY_TARGET
    if not destination.parent.is_dir() or destination.parent.is_symlink():
        raise ValueError("The installed console package has no onboarding module for the create-time-only list")
    destination.write_bytes(source.read_bytes())
    (target / KIT_GUARD_TARGET).write_bytes(guard.read_bytes())
    (target / TAG_POLICY_TARGET).write_bytes(tags.read_bytes())
    (target / MODEL_LIMITS_TARGET).write_bytes(limits.read_bytes())
    (target / VALUE_OWNERS_TARGET).write_bytes(owners.read_bytes())


# The hardening profile, shipped where demo_mode.MODE_FILE looks in Lambda (the repo is not above the package).
HARDENING_SOURCE = ROOT / "production/hardening.toml"
HARDENING_TARGET = PurePosixPath("aigp_console_api/hardening.toml")


def add_hardening_profile(target: Path, source: Path = HARDENING_SOURCE):
    """Copy the profile into the installed console package; a missing package or file fails the build."""
    destination = target / HARDENING_TARGET
    if not destination.parent.is_dir() or destination.parent.is_symlink():
        raise ValueError("The installed console package is missing; cannot ship hardening.toml")
    destination.write_bytes(source.read_bytes())


def add_assistant_pack(target: Path, root: Path = ROOT) -> str:
    """Generate the assistant's docs pack and code map into the installed console package; returns its digest."""
    from aigp_console_api.aigp_agents import knowledge

    return knowledge.write_bundled(target, root)


def lambda_entries(target: Path) -> dict[str, bytes]:
    """Every installed file (no bytecode caches) by its archive name, after the link and special-entry checks."""
    return {path.relative_to(target).as_posix(): path.read_bytes() for path in installed_files(target)
            if "__pycache__" not in path.relative_to(target).parts}


def write_lambda_archive(target: Path, archive: Path, entries: dict[str, bytes] | None = None):
    """Validate all entries before exclusively creating the deterministic archive."""
    entries = lambda_entries(target) if entries is None else entries
    with zipfile.ZipFile(archive, "x", compression=zipfile.ZIP_DEFLATED, compresslevel=9) as bundle:
        for name in sorted(entries):
            info = zipfile.ZipInfo(name, date_time=(1980, 1, 1, 0, 0, 0))
            info.compress_type = zipfile.ZIP_DEFLATED
            info.external_attr = 0o644 << 16
            bundle.writestr(info, entries[name])


# DR24 A6: one Lambda artifact per component, so a component's code rolls only when its own code changed. The
# Console zip (console-lambda.zip: API, worker, outbox, reference, claims) keeps the whole installed tree; each
# component zip keeps every dependency and only the aigp_console_api modules its handler modules import.
CONSOLE_PACKAGE = "aigp_console_api"
COMPONENT_ARTIFACTS = {
    "gateway-interceptors": ("aigp_console_api.providers.aws.shared_gateway",),  # shared-interceptors.yaml
    # hookup-flow.yaml TaskFunction and provisioning-flow.yaml ProvisioningTaskFunction (T8.13): one task artifact
    "hookup-task": ("aigp_console_api.onboarding.hookup_lambda", "aigp_console_api.onboarding.provisioning_lambda",
                    "aigp_console_api.onboarding.gateway_operator"),  # T10.13 GatewayOperatorTaskFunction
}
# T8.13: the templates a Control flow deploys by pinned S3 version, rendered as host.py plans them. Console `up`
# uploads each (templates/<sha256>.json) and records it in the live-state register as artifacts.<name>.
TEMPLATE_ARTIFACTS = {"use-case-binding": "apps/console/infra/use-case-binding.yaml"}
_MODULE_NAME = re.compile(r"aigp_console_api(?:\.[A-Za-z_][A-Za-z0-9_]*)*")


def module_file(root: Path, name: str) -> Path | None:
    """Return the source file for a dotted module name under root, or None."""
    path = root.joinpath(*name.split("."))
    return next((item for item in (path / "__init__.py", path.with_suffix(".py")) if item.is_file()), None)


def module_closure(root: Path, handlers) -> dict[str, Path]:
    """The aigp_console_api modules under ``root`` that ``handlers`` import, with their parent packages.

    Every import statement counts (also one inside a function), and so does a string naming a module (an
    ``importlib.import_module`` reference), except imports inside a module-level ``__getattr__`` (PEP 562 lazy
    attributes: the package's ``create_app`` loads the web app only when asked). A missing handler fails the build.
    """
    import ast

    found, pending = {}, list(handlers)
    for name in handlers:
        if module_file(root, name) is None:
            raise ValueError(f"Component handler module is not in the installed package: {name}")
    while pending:
        name = pending.pop()
        path = module_file(root, name)
        if name in found or path is None:
            continue
        found[name] = path
        parts = name.split(".")
        pending += [".".join(parts[:index]) for index in range(1, len(parts))]
        tree = ast.parse(path.read_bytes())
        lazy = {id(node) for item in tree.body if isinstance(item, ast.FunctionDef) and item.name == "__getattr__"
                for node in ast.walk(item)}
        package = parts if path.name == "__init__.py" else parts[:-1]
        for node in ast.walk(tree):
            if id(node) in lazy:
                continue
            if isinstance(node, ast.Import):
                pending += [alias.name for alias in node.names]
            elif isinstance(node, ast.ImportFrom):
                base = ".".join(package[:len(package) - node.level + 1] + ([node.module] if node.module else [])) \
                    if node.level else node.module or ""
                pending += [base, *(f"{base}.{alias.name}" for alias in node.names)]
            elif isinstance(node, ast.Constant) and isinstance(node.value, str):
                pending += _MODULE_NAME.findall(node.value)
        pending = [item for item in pending if item.split(".")[0] == CONSOLE_PACKAGE]
    return found


def component_entries(target: Path, handlers) -> dict[str, bytes]:
    """The component's archive entries: every file outside aigp_console_api, the closure's modules and the data
    files beside them; the Console distribution's RECORD lists only the kept files, so it, too, depends on them only."""
    entries = lambda_entries(target)
    modules = module_closure(target, handlers)
    kept = {path.relative_to(target).as_posix() for path in modules.values()}
    directories = {PurePosixPath(name).parent for name in kept}
    selected = {name: content for name, content in entries.items()
                if not name.startswith(CONSOLE_PACKAGE + "/") or name in kept
                or (not name.endswith(".py") and PurePosixPath(name).parent in directories)}
    records = [name for name in selected if name.startswith(CONSOLE_PACKAGE + "-") and name.endswith(".dist-info/RECORD")]
    if len(records) != 1:
        raise ValueError("A component artifact needs exactly one installed Console distribution RECORD")
    rows = [row for row in csv.reader(io.StringIO(selected[records[0]].decode("utf-8"), newline=""))
            if row and row[0] in selected]
    output = io.StringIO(newline="")
    csv.writer(output, lineterminator="\n").writerows(rows)
    selected[records[0]] = output.getvalue().encode("utf-8")
    return selected


def write_component_archives(target: Path, output: Path) -> dict:
    """One deterministic zip per component (COMPONENT_ARTIFACTS); the manifest records each digest."""
    artifacts = {}
    for name, handlers in COMPONENT_ARTIFACTS.items():
        archive = output / f"{name}.zip"
        entries = component_entries(target, handlers)
        write_lambda_archive(target, archive, entries)
        artifacts[name] = {"file": archive.name, "sha256": digest(archive), "size": archive.stat().st_size,
                           "handlers": list(handlers),
                           "modules": sum(1 for item in entries if item.startswith(CONSOLE_PACKAGE + "/")
                                          and item.endswith(".py"))}
    return artifacts


def write_template_artifacts(output: Path, render=None) -> dict:
    """Each TEMPLATE_ARTIFACTS template rendered (iam_render, as host.py plans it) into canonical JSON."""
    if render is None:
        import importlib.util
        spec = importlib.util.spec_from_file_location("bundle_host", Path(__file__).with_name("host.py"))
        host = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(host)
        render = host.load_planned_template
    templates = {}
    for name, path in TEMPLATE_ARTIFACTS.items():
        target = output / f"{name}.json"
        target.write_bytes(json.dumps(render(ROOT / path), sort_keys=True, separators=(",", ":")).encode())
        templates[name] = {"file": target.name, "sha256": digest(target), "size": target.stat().st_size}
    return templates


def build(sdk_bundle: Path, output: Path, public_key: Path, environment: str):
    """Build the full hosting bundle (SDK wheels, Console Lambda, web assets, manifest) into a new output folder; the
    SDK release must verify under ``environment``'s release trust anchor."""
    if output.exists() or output.is_symlink():
        raise ValueError("Bundle output already exists")
    current = revision()
    sdk_version, sdk_wheels = release_wheels(ROOT, public_key, sdk_bundle, anchor=release_anchor(environment))
    if sdk_release_source(ROOT) == "signed-candidate":
        require_fresh_sdk_candidate(sdk_bundle / SIGNED_MANIFEST)
    api_version = console_api_version(ROOT)
    for filename, expected in sdk_wheels.items():
        if digest(sdk_bundle / filename) != expected:
            raise ValueError(f'SDK asset differs from the signed published {sdk_version} release: {filename}')
        verify_wheel_identity(sdk_bundle / filename, name=filename.split("-")[0].replace("_", "-"),
                              version=sdk_version)
    output.mkdir(parents=True)
    # Public material only. Hosting configuration repeats cryptographic
    # verification against the independent reviewed SPKI trust anchor.
    release_key = output / 'release-public-key'
    release_key.write_bytes(public_key.read_bytes())
    if sdk_release_source(ROOT) == "signed-candidate":
        (output / "publication").mkdir()
        for name in (SIGNED_MANIFEST, SIGNED_MANIFEST_SIGNATURE):
            shutil.copyfile(sdk_bundle / name, output / name)
    wheels = output / 'wheels' / current
    wheels.mkdir(parents=True, exist_ok=True)
    run('uv', 'build', '--package', 'aigp-console-api', '--no-sources', '--out-dir', str(wheels))
    console_wheel = select_console_wheel(wheels, api_version)
    inputs = output / 'lambda.exact-inputs.txt'
    exact_requirements(ROOT / LAMBDA_REQUIREMENTS,
                       sdk_bundle=sdk_bundle, sdk_wheels=sdk_wheels,
                       console_wheel=console_wheel, output=inputs)
    requirements = output / 'lambda.requirements.txt'
    run('uv', 'pip', 'compile', str(inputs),
        '--python-version', '3.12', '--python-platform', 'aarch64-manylinux2014', '--only-binary', ':all:',
        '--find-links', str(sdk_bundle), '--find-links', str(wheels), '--generate-hashes', '--no-header',
        '--no-annotate', '--output-file', str(requirements))
    target = output / 'lambda'
    run('uv', 'pip', 'install', '--target', str(target), '--python-version', '3.12',
        '--python-platform', 'aarch64-manylinux2014', '--only-binary', ':all:', '--require-hashes',
        '--find-links', str(sdk_bundle), '--find-links', str(wheels), '-r', str(requirements))
    verify_installed_sdk(target, sdk_bundle, sdk_wheels)
    portable_installation = normalize_installer_artifacts(
        target, tuple(sdk_bundle / filename for filename in sdk_wheels) + (console_wheel,))
    verify_installed_sdk(target, sdk_bundle, sdk_wheels)
    schema_runtime = verify_runtime_schema_dependencies(target, console_wheel)
    native = verify_native_architecture(target)
    add_create_time_only(target)
    add_hardening_profile(target)
    assistant_pack = add_assistant_pack(target)
    archive = output / 'console-lambda.zip'
    write_lambda_archive(target, archive)
    artifacts = write_component_archives(target, output)
    templates = write_template_artifacts(output)
    web_assets = build_web(output)
    manifest = {'schema_version': 1, 'sdk_version': sdk_version, 'console_api_version': api_version,
                'console_api_wheel_sha256': digest(console_wheel),
                'sdk_assets': sdk_wheels,
                'release_public_key_sha256': digest(release_key),
                # The environment whose trust anchor verified the SDK: host.py configure verifies again under it.
                'release_environment': environment,
                'source_revision': current, 'kit_revisions': kit_revisions(),
                'lambda_sha256': digest(archive), 'lambda_size': archive.stat().st_size,
                'artifacts': artifacts,
                'templates': templates,
                'requirements_sha256': digest(requirements), 'native_architecture': 'aarch64', 'native_modules': native,
                'runtime_schema_validation': schema_runtime,
                'assistant_pack_digest': assistant_pack,
                'portable_installation': portable_installation,
                'web_assets': web_assets}
    (output / 'bundle.json').write_text(json.dumps(manifest, indent=2) + '\n')
    print(json.dumps({'lambda_sha256': manifest['lambda_sha256'], 'native_modules': len(native),
                      'artifacts': {name: item['sha256'] for name, item in artifacts.items()},
                      'sdk_version': sdk_version, 'console_api_version': api_version}))


# The signed SDK candidate `publication candidate` writes (codeartifact-publication.toml evidence directory's parent).
CANDIDATE_BUNDLE = ROOT / "build/packaging/harness"


def publish_candidate(root: Path = ROOT):
    """`python -m agentic_harness_testing.publication candidate`: the signed SDK candidate at HEAD (KMS signs it, so
    HARNESS_RELEASE_SIGNING_KEY_ARN and the live-check credentials must be set)."""
    from agentic_harness_testing.publication.__main__ import main

    if main(["candidate", "--repository-root", str(root)]):
        raise RuntimeError("the SDK candidate was not written")


def rebuild(output: Path = ROOT / "build/console", *, environment: str, candidate=publish_candidate, bundle=None):
    """The signed SDK candidate, then the bundle, both at HEAD: .local-secrets/bundle.sh and host.py's stale-round
    rebuild. The release public key is the one the current bundle carries (build verifies it against the trust
    anchor). Files only the old bundle had (np-steps plans) are kept; a failed build restores the old bundle."""
    bundle = bundle or build
    output = output.absolute()
    previous = output.with_name(f"{output.name}.prev")
    if not (output / "release-public-key").is_file():
        raise ValueError(f"{output} has no release-public-key to build with; run the first build by hand")
    shutil.rmtree(CANDIDATE_BUNDLE, ignore_errors=True)
    candidate()
    shutil.rmtree(previous, ignore_errors=True)
    output.rename(previous)
    try:
        bundle(CANDIDATE_BUNDLE, output, previous / "release-public-key", environment)
    except BaseException:
        shutil.rmtree(output, ignore_errors=True)
        previous.rename(output)
        raise
    for item in previous.iterdir():
        if not (output / item.name).exists():
            shutil.move(item, output / item.name)
    shutil.rmtree(previous)
    return json.loads((output / "bundle.json").read_text())


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--rebuild', action='store_true',
                        help='the signed SDK candidate and the full bundle at HEAD, with the current bundle\'s key')
    parser.add_argument('--sdk-bundle', type=Path)
    parser.add_argument('--release-public-key', type=Path, help='Public signing key whose SPKI fingerprint matches the reviewed trust anchor')
    parser.add_argument('--environment', help="Full build and --rebuild: the environment whose [release] "
                        "public_key_spki_sha256 is the trust anchor")
    parser.add_argument('--web-only', action='store_true')
    parser.add_argument('--output', type=Path, default=ROOT / 'build/console')
    args = parser.parse_args()
    if not args.web_only and not args.environment:
        parser.error('--environment is required for a full build and --rebuild (its release trust anchor)')
    if args.rebuild:
        rebuild(args.output, environment=args.environment)
    elif args.web_only:
        web_only(args.output.resolve())
    elif args.sdk_bundle and args.release_public_key:
        build(args.sdk_bundle.resolve(), args.output.absolute(), args.release_public_key.resolve(), args.environment)
    else:
        parser.error('--sdk-bundle and --release-public-key are required for a full build')
