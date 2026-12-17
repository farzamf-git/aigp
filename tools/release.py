"""One release command (plan X-10): cut, sign and publish an np pre-release, then record it.

    uv run python tools/release.py cut --release-public-key key.der --environment np            # dry run: the plan
    uv run python tools/release.py cut --release-public-key key.der --environment np --execute  # runs it
    uv run python tools/release.py cut --channel release ...                    # production release (X-4)
    uv run python tools/release.py check                                        # gate step, no AWS
    uv run python tools/release.py fresh-clone --output DIR                     # gate step F8.1, F8.5

`cut` runs the existing release ceremony (blueprints/release/README.md) in order: build and
KMS-sign the candidate, publish, promote and verify in the np CodeArtifact repository pair,
write the receipt and attestation, build the Console bundle, verify it with host.py's own
verifier, and write one release record that names the gate profile. The record is written last
(race fix E1). The `release` channel is the production release pair: it takes only a final
version and only under the `production` gate profile (race fix E2, plan X-4).
"""

from __future__ import annotations

import argparse
import functools
import hashlib
import importlib.util
import json
import subprocess
import sys
import tomllib
from collections.abc import Callable, Sequence
from pathlib import Path

from packaging.version import InvalidVersion, Version

ROOT = Path(__file__).resolve().parents[1]
RELEASE = Path("blueprints/release")
RECORDS = RELEASE / "records"
RECORD_SCHEMA = "aigp.release-record.v1"
PRODUCTION_CHANNEL = "release"
RECORD_KEYS = frozenset({
    "schema_version", "version", "channel", "gate_profile", "source_revision", "registry",
    "distributions", "wheels", "bundle_manifest_sha256", "lambda_sha256", "receipt_sha256",
    "attestation_sha256", "host_verification",
})
ARTIFACTS = Path("build/packaging/harness")
BUNDLE = Path("build/console")

Runner = Callable[[Sequence[str], Path], None]


def _run(argv: Sequence[str], cwd: Path) -> None:
    subprocess.run(argv, cwd=cwd, check=True)


def _toml(root: Path, name: str) -> dict:
    return tomllib.loads((root / name).read_text(encoding="utf-8"))


def _sha(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


def channel_config(root: Path, channel: str) -> dict[str, str]:
    """The channel's repository entry; a channel may never name the release repository pair."""
    channels = _toml(root, f"{RELEASE}/codeartifact-publication.toml").get("channels", {})
    if channel not in channels:
        raise ValueError(f"Unknown release channel {channel!r}; known: {sorted(channels)}")
    entry = channels[channel]
    names = {"stack_name", "staging_repository_name", "release_repository_name"}
    if set(entry) != names or not all(isinstance(entry[name], str) and entry[name] for name in names):
        raise ValueError(f"Release channel {channel!r} must name exactly {sorted(names)}")
    # The shared release stack and the template's default repository names are the release pair;
    # only the production channel may name them, and it must name exactly them.
    reserved = {"aigp-agentic-harness-packages", "harness-staging", "harness-release"}
    if channel == PRODUCTION_CHANNEL:
        if set(entry.values()) != reserved:
            raise ValueError(f"Release channel {channel!r} must name the release repository pair {sorted(reserved)}")
    elif reserved & set(entry.values()):
        raise ValueError(f"Release channel {channel!r} must not reuse the release repository pair")
    return entry


def gate_profile(root: Path) -> str:
    mode = _toml(root, "production/hardening.toml")["mode"]
    if mode not in {"demo", "production"}:
        raise ValueError(f"Unknown gate profile {mode!r}")
    return mode


def released_versions(root: Path) -> list[Version]:
    return [Version(path.stem) for directory in (RELEASE / "releases", RECORDS)
            if (root / directory).is_dir() for path in (root / directory).glob("*.json")]


def preflight(root: Path, channel: str) -> dict[str, str]:
    """Refuse a dirty tree, a non-pre-release version and a version that is not newer."""
    status = subprocess.run(("git", "status", "--porcelain", "--untracked-files=all"),
                            cwd=root, check=True, capture_output=True, text=True).stdout
    if status.strip():
        raise ValueError("Release refuses a dirty tree; commit or remove:\n" + status)
    raw = _toml(root, f"{RELEASE}/version.toml")["version"]
    try:
        version = Version(raw)
    except InvalidVersion as error:
        raise ValueError(f"version.toml holds an invalid version {raw!r}") from error
    if str(version) != raw:
        raise ValueError(f"version.toml must hold the normalized version {version}")
    newest = max(released_versions(root), default=None)
    if newest is not None and version <= newest:
        raise ValueError(f"Version {raw} is not newer than the last release {newest}; advance version.toml")
    if channel == "np" and (not version.is_devrelease or version.local):
        raise ValueError(f"np pre-releases must be a .devN version, not {raw}")
    if channel == PRODUCTION_CHANNEL:
        if version.is_prerelease or version.is_postrelease or version.local:
            raise ValueError(f"A production release must be a final version, not {raw}")
        if gate_profile(root) != "production":
            raise ValueError("A production release needs the production gate profile; set mode = \"production\"")
    hardening = _toml(root, "production/hardening.toml")
    if hardening["profiles"][hardening["mode"]].get("platform", {}).get("sdk_release") != "published":
        # The signed-candidate profile builds the bundle from the candidate; it has no publish step.
        raise ValueError("Release cut needs sdk_release = \"published\" in the active hardening profile")
    return {"version": raw, "channel": channel, "gate_profile": gate_profile(root),
            **channel_config(root, channel)}


def ceremony(version: str, public_key: Path, environment: str) -> list[tuple[str, tuple[str, ...]]]:
    """The README release steps, in order, as argv lists (run from the repository root); the Console bundle verifies
    the release under ``environment``'s trust anchor (its data file's [release] public_key_spki_sha256)."""
    python = (sys.executable, "-m")
    publication = (*python, "agentic_harness_testing.publication")
    packages = (*python, "agentic_harness_delivery.cli.manage_harness_packages", "--repository-root", ".")
    signed = str(ARTIFACTS / "publication")
    return [
        ("versions", (*publication, "versions", "--check")),
        ("candidate", (*publication, "candidate", "--repository-root", ".")),
        ("publish", (*packages, "publish", "--artifacts", str(ARTIFACTS))),
        ("promote", (*packages, "promote")),
        ("verify", (*packages, "verify")),
        ("receipt", (*publication, "receipts", "--write", "--verification-evidence",
                     f"build/release/promotions/{version}-verify.json")),
        ("attestation", (*publication, "attestation", "--write", "--repository-root", ".",
                         "--receipt", f"{RELEASE}/releases/{version}.json",
                         "--manifest", f"{signed}/release-manifest.json",
                         "--signature", f"{signed}/release-manifest.signature.json",
                         "--output", f"{RELEASE}/attestations/{version}.json")),
        ("console-bundle", (sys.executable, "apps/console/infra/tools/build_bundle.py",
                            "--sdk-bundle", str(ARTIFACTS), "--release-public-key", str(public_key),
                            "--environment", environment, "--output", str(BUNDLE))),
    ]


def require_channel_binding(root: Path, plan: dict[str, str]):
    """The outputs the ceremony and host.py read must be the channel's own repository pair."""
    from agentic_harness_delivery.cd.codeartifact import (
        PackagePublicationPolicy,
        PackageRepositoryBinding,
    )

    policy = PackagePublicationPolicy.load(root)
    binding = PackageRepositoryBinding.load(policy.deployment_outputs_path)
    actual = (binding.stack_name, binding.staging_repository_name, binding.release_repository_name)
    expected = (plan["stack_name"], plan["staging_repository_name"], plan["release_repository_name"])
    if actual != expected:
        raise ValueError(f"CodeArtifact outputs name {actual}, not the {plan['channel']} entry {expected}")
    policy.require_publication()  # both reviewed switches open and a signing key set, before any step
    return binding


@functools.cache
def _host():
    spec = importlib.util.spec_from_file_location("aigp_release_host", ROOT / "apps/console/infra/tools/host.py")
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def record_release(root: Path, plan: dict[str, str], binding) -> Path:
    """Verify the built bundle with host.py's verifier, then write the one release record."""
    host = _host()
    if host.ROOT.resolve() != root.resolve():
        raise ValueError("host.py verifies a different repository root")
    manifest_path = root / BUNDLE / "bundle.json"
    manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
    verified = host.published_release_configuration(
        manifest, root / BUNDLE, account=binding.account_id, region=binding.region,
    )
    if verified["version"] != plan["version"]:
        raise ValueError("host.py verified a different version than this cut")
    record = {
        "schema_version": RECORD_SCHEMA,
        "version": plan["version"],
        "channel": plan["channel"],
        "gate_profile": plan["gate_profile"],
        "source_revision": verified["source_revision"],
        "registry": verified["registry"],
        "distributions": verified["distributions"],
        "wheels": manifest["sdk_assets"],
        "bundle_manifest_sha256": _sha(manifest_path),
        "lambda_sha256": manifest["lambda_sha256"],
        "receipt_sha256": _sha(root / RELEASE / "releases" / f"{plan['version']}.json"),
        "attestation_sha256": _sha(root / RELEASE / "attestations" / f"{plan['version']}.json"),
        "host_verification": verified,
    }
    path = root / RECORDS / f"{plan['version']}.json"
    content = json.dumps(record, indent=2, sort_keys=True) + "\n"
    if path.exists() and path.read_text(encoding="utf-8") != content:
        raise ValueError(f"Release record {path.name} already exists with different content")
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(content, encoding="utf-8")
    load_record(path)
    print(json.dumps({"record": str(path.relative_to(root)), "host_verification": verified}))
    return path


def load_record(path: Path) -> dict:
    """Read one record back and refuse anything incomplete or inconsistent."""
    record = json.loads(path.read_text(encoding="utf-8"))
    if not isinstance(record, dict) or set(record) != RECORD_KEYS or record["schema_version"] != RECORD_SCHEMA:
        raise ValueError(f"Release record {path.name} does not match {RECORD_SCHEMA}")
    if record["version"] != path.stem or record["host_verification"].get("version") != path.stem:
        raise ValueError(f"Release record {path.name} names a different version")
    if record["gate_profile"] not in {"demo", "production"}:
        raise ValueError(f"Release record {path.name} names no known gate profile")
    if record["source_revision"] != record["host_verification"].get("source_revision"):
        raise ValueError(f"Release record {path.name} differs from its host.py verification")
    return record


def cut(root: Path, channel: str, public_key: Path, *, environment: str, execute: bool,
        run: Runner = _run) -> Path | None:
    plan = preflight(root, channel)
    steps = ceremony(plan["version"], public_key, environment)
    print(json.dumps({"plan": plan, "steps": [name for name, _ in steps], "execute": execute}, indent=2))
    if not execute:
        return None
    if not public_key.is_file():
        raise ValueError(f"Release public key is missing: {public_key}")
    binding = require_channel_binding(root, plan)
    for name, argv in steps:
        print(f"release: {name}", flush=True)
        run(argv, root)
    return record_release(root, plan, binding)


def check(root: Path) -> None:
    """Gate step: every channel entry is valid and every record reads back."""
    for channel in _toml(root, f"{RELEASE}/codeartifact-publication.toml").get("channels", {}):
        channel_config(root, channel)
    gate_profile(root)
    for path in sorted((root / RECORDS).glob("*.json")):
        load_record(path)


def fresh_clone(root: Path, output: Path, run: Runner = _run) -> None:
    """F8.1 and F8.5: the committed tree alone syncs frozen with every extra and passes its packaging tests."""
    if output.exists():
        raise ValueError(f"Fresh-clone directory already exists: {output}")
    run(("git", "clone", "--quiet", "--no-hardlinks", str(root), str(output)), root)
    run(("uv", "sync", "--frozen", "--all-packages", "--all-extras"), output)
    # The clone's own hardening profile decides whether tests/packaging runs or is skipped.
    run(("uv", "run", "--no-sync", "pytest", "-q", "tests/packaging"), output)


def main(argv: Sequence[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    commands = parser.add_subparsers(dest="command", required=True)
    cut_parser = commands.add_parser("cut", help="cut one pre-release (dry run unless --execute)")
    cut_parser.add_argument("--channel", default="np")
    cut_parser.add_argument("--release-public-key", type=Path, required=True,
                            help="DER or PEM public key of the KMS release signing key")
    cut_parser.add_argument("--environment", required=True,
                            help="the environment whose [release] public_key_spki_sha256 is the trust anchor")
    cut_parser.add_argument("--execute", action="store_true", help="run the plan; without it nothing runs")
    commands.add_parser("check", help="validate channel entries and release records (no AWS)")
    clone_parser = commands.add_parser("fresh-clone", help="sync and test a clean clone of HEAD (no AWS)")
    clone_parser.add_argument("--output", type=Path, required=True, help="new directory for the clone")
    arguments = parser.parse_args(argv)
    if arguments.command == "check":
        check(ROOT)
    elif arguments.command == "fresh-clone":
        fresh_clone(ROOT, arguments.output.resolve())
    else:
        cut(ROOT, arguments.channel, arguments.release_public_key.resolve(), environment=arguments.environment,
            execute=arguments.execute)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
