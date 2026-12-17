"""Generate and validate non-secret receipts from authoritative release evidence."""

from __future__ import annotations

import json
import re
from dataclasses import asdict, dataclass
from datetime import datetime
from pathlib import Path
from typing import Any

from agentic_harness_delivery.cd.codeartifact import PackageCandidateManifest
from agentic_harness_testing.publication.source_fingerprints import (
    distribution_source_fingerprints,
)
from agentic_harness_testing.publication.versioning import load_release_version

_SHA256 = re.compile(r"^[0-9a-f]{64}$")
_RECEIPT_FIELDS = frozenset(
    {"schema_version", "release_version", "published_at", "packages", "supply_chain"}
)
_PACKAGE_FIELDS = frozenset({"name", "release_revision", "source_sha256", "assets"})
_SUPPLY_CHAIN_FIELDS_V2 = frozenset(
    {
        "manifest_sha256",
        "hashes_sha256",
        "sbom_sha256",
        "signature_sha256",
        "signature_algorithm",
        "source_binding",
        "source_revision",
    }
)
_SUPPLY_CHAIN_FIELDS_V3 = _SUPPLY_CHAIN_FIELDS_V2 | {"source_repository"}
_REVISION = re.compile(r"^[A-Za-z0-9+/=]+$")
_PACKAGES = frozenset(
    {
        "aigp-agentic-harness",
        "aigp-agentic-harness-delivery",
        "aigp-agentic-harness-testing",
    }
)
_SIGNING_ALGORITHMS = frozenset({"ECDSA_SHA_256", "RSASSA_PSS_SHA_256"})


@dataclass(frozen=True, slots=True)
class ReleaseReceiptPackage:
    """One verified release package with its immutable source and asset binding."""

    name: str
    release_revision: str
    source_sha256: str
    assets: dict[str, str]


@dataclass(frozen=True, slots=True)
class ReleaseReceiptSupplyChain:
    """Non-secret digest projection of the signed candidate evidence."""

    manifest_sha256: str
    hashes_sha256: str
    sbom_sha256: str
    signature_sha256: str
    signature_algorithm: str
    source_binding: str
    source_repository: str | None
    source_revision: str | None


@dataclass(frozen=True, slots=True)
class ReleaseReceipt:
    """Checked-in proof that an exact signed candidate reached the release repository."""

    schema_version: str
    release_version: str
    published_at: str
    packages: tuple[ReleaseReceiptPackage, ...]
    supply_chain: ReleaseReceiptSupplyChain

    def document(self) -> dict[str, Any]:
        """Return a deterministic JSON-compatible receipt."""

        return asdict(self)


def _json_object(path: Path, *, label: str) -> dict[str, Any]:
    if not path.is_file():
        raise RuntimeError(f"{label} is unavailable: {path}")
    try:
        value = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, UnicodeDecodeError, json.JSONDecodeError) as exc:
        raise RuntimeError(f"{label} is not valid JSON") from exc
    if not isinstance(value, dict):
        raise RuntimeError(f"{label} must be a JSON object")
    return value


def _canonical_bytes(document: dict[str, Any]) -> bytes:
    return (json.dumps(document, indent=2, sort_keys=True) + "\n").encode("utf-8")


def _validated_verification_packages(
    verification: dict[str, Any],
    candidate: PackageCandidateManifest,
) -> tuple[ReleaseReceiptPackage, ...]:
    if (
        verification.get("schema_version") != "1"
        or verification.get("operation") != "verify"
        or verification.get("release_version") != candidate.release_version
    ):
        raise RuntimeError("terminal verification evidence does not match the candidate")
    raw_packages = verification.get("packages")
    if not isinstance(raw_packages, list):
        raise RuntimeError("terminal verification evidence contains no packages")
    verified = {
        str(item.get("name") or ""): item
        for item in raw_packages
        if isinstance(item, dict)
    }
    source_fingerprints = {
        item.distribution: item.sha256
        for item in candidate.supply_chain.source_fingerprints
    }
    if set(verified) != {package.name for package in candidate.packages}:
        raise RuntimeError("terminal verification package set differs from the candidate")

    packages: list[ReleaseReceiptPackage] = []
    for candidate_package in candidate.packages:
        evidence = verified[candidate_package.name]
        assets = evidence.get("assets")
        expected_assets = {
            asset.filename: asset.sha256 for asset in candidate_package.assets
        }
        if (
            evidence.get("version") != candidate.release_version
            or not isinstance(assets, dict)
            or assets != expected_assets
        ):
            raise RuntimeError(
                f"terminal verification does not match {candidate_package.name}"
            )
        revision = str(evidence.get("release_revision") or "")
        if not revision:
            raise RuntimeError(
                f"terminal verification has no revision for {candidate_package.name}"
            )
        packages.append(
            ReleaseReceiptPackage(
                name=candidate_package.name,
                release_revision=revision,
                source_sha256=source_fingerprints[candidate_package.name],
                assets=dict(sorted(expected_assets.items())),
            )
        )
    return tuple(packages)


def generate_release_receipt(
    repository_root: Path,
    *,
    candidate_path: Path,
    verification_evidence_path: Path,
    output_path: Path | None = None,
) -> Path:
    """Derive one receipt without copying account, role, endpoint, or key identifiers."""

    repository_root = repository_root.resolve()
    candidate = PackageCandidateManifest.load(candidate_path)
    verification = _json_object(
        verification_evidence_path,
        label="terminal release verification evidence",
    )
    published_at = str(verification.get("created_at") or "")
    if not published_at:
        raise RuntimeError("terminal verification evidence has no creation time")
    packages = _validated_verification_packages(verification, candidate)
    supply_chain = candidate.supply_chain
    receipt = ReleaseReceipt(
        schema_version="3",
        release_version=candidate.release_version,
        published_at=published_at,
        packages=packages,
        supply_chain=ReleaseReceiptSupplyChain(
            manifest_sha256=supply_chain.manifest_sha256,
            hashes_sha256=supply_chain.hashes_sha256,
            sbom_sha256=supply_chain.sbom_sha256,
            signature_sha256=supply_chain.signature_sha256,
            signature_algorithm=supply_chain.signing_algorithm,
            source_binding="signed-manifest",
            source_repository=supply_chain.source_repository,
            source_revision=supply_chain.source_revision,
        ),
    )
    destination = output_path or (
        repository_root
        / "blueprints"
        / "release"
        / "releases"
        / f"{candidate.release_version}.json"
    )
    content = _canonical_bytes(receipt.document())
    if destination.exists() and destination.read_bytes() != content:
        raise RuntimeError(f"refusing to overwrite different release receipt: {destination}")
    destination.parent.mkdir(parents=True, exist_ok=True)
    destination.write_bytes(content)
    validate_release_receipt(destination)
    return destination


def validate_release_receipt(path: Path) -> ReleaseReceipt:
    """Validate one receipt's schema, package coverage, digests, and secrecy."""

    document = _json_object(path, label="release receipt")
    if set(document) != _RECEIPT_FIELDS:
        raise RuntimeError("release receipt contains unsupported top-level fields")
    schema_version = str(document.get("schema_version") or "")
    if schema_version not in {"2", "3"}:
        raise RuntimeError("unsupported release receipt schema")
    raw_packages = document.get("packages")
    raw_supply_chain = document.get("supply_chain")
    if not isinstance(raw_packages, list) or not isinstance(raw_supply_chain, dict):
        raise RuntimeError("release receipt is incomplete")
    if any(not isinstance(item, dict) or set(item) != _PACKAGE_FIELDS for item in raw_packages):
        raise RuntimeError("release receipt package fields are invalid")
    expected_supply_chain_fields = (
        _SUPPLY_CHAIN_FIELDS_V2 if schema_version == "2" else _SUPPLY_CHAIN_FIELDS_V3
    )
    if set(raw_supply_chain) != expected_supply_chain_fields:
        raise RuntimeError("release receipt supply-chain fields are invalid")
    if schema_version == "2":
        raw_supply_chain = {**raw_supply_chain, "source_repository": None}
    try:
        packages = tuple(ReleaseReceiptPackage(**item) for item in raw_packages)
        supply_chain = ReleaseReceiptSupplyChain(**raw_supply_chain)
    except (TypeError, ValueError) as exc:
        raise RuntimeError("release receipt fields are invalid") from exc
    if {item.name for item in packages} != _PACKAGES or len(packages) != len(_PACKAGES):
        raise RuntimeError("release receipt must cover the three coordinated distributions")
    for package in packages:
        if (
            _REVISION.fullmatch(package.release_revision) is None
            or _SHA256.fullmatch(package.source_sha256) is None
            or len(package.assets) != 2
            or any(_SHA256.fullmatch(digest) is None for digest in package.assets.values())
            or sum(name.endswith(".whl") for name in package.assets) != 1
            or sum(name.endswith(".tar.gz") for name in package.assets) != 1
        ):
            raise RuntimeError(f"release receipt package is invalid: {package.name}")
    for digest in (
        supply_chain.manifest_sha256,
        supply_chain.hashes_sha256,
        supply_chain.sbom_sha256,
        supply_chain.signature_sha256,
    ):
        if _SHA256.fullmatch(digest) is None:
            raise RuntimeError("release receipt supply-chain digest is invalid")
    if supply_chain.signature_algorithm not in _SIGNING_ALGORITHMS:
        raise RuntimeError("release receipt signing algorithm is invalid")
    if supply_chain.source_binding == "signed-manifest":
        if schema_version == "2":
            if supply_chain.source_revision is not None:
                raise RuntimeError("legacy signed source binding cannot claim a repository revision")
        elif (
            not isinstance(supply_chain.source_repository, str)
            or re.fullmatch(
                r"[A-Za-z0-9][A-Za-z0-9._-]{1,127}",
                supply_chain.source_repository,
            )
            is None
            or not isinstance(supply_chain.source_revision, str)
            or re.fullmatch(r"[0-9a-f]{40}", supply_chain.source_revision) is None
        ):
            raise RuntimeError(
                "signed source binding requires an exact repository and Git revision"
            )
    else:
        raise RuntimeError("release receipt source binding is invalid")
    if not document.get("release_version") or not document.get("published_at"):
        raise RuntimeError("release receipt version and publication time are required")
    try:
        datetime.fromisoformat(str(document["published_at"]))
    except ValueError as exc:
        raise RuntimeError("release receipt publication time is invalid") from exc
    return ReleaseReceipt(
        schema_version=schema_version,
        release_version=str(document.get("release_version") or ""),
        published_at=str(document.get("published_at") or ""),
        packages=packages,
        supply_chain=supply_chain,
    )


def check_release_source_immutability(repository_root: Path) -> None:
    """Reject source changes under a canonical version that is already released."""

    repository_root = repository_root.resolve()
    releases = repository_root / "blueprints" / "release" / "releases"
    receipts = tuple(
        validate_release_receipt(path) for path in sorted(releases.glob("*.json"))
    )
    current_version = load_release_version(repository_root).value
    current = next(
        (receipt for receipt in receipts if receipt.release_version == current_version),
        None,
    )
    if current is None:
        return
    expected = {package.name: package.source_sha256 for package in current.packages}
    actual = {
        fingerprint.distribution: fingerprint.sha256
        for fingerprint in distribution_source_fingerprints(repository_root)
    }
    if actual != expected:
        changed = sorted(
            name
            for name in set(actual) | set(expected)
            if actual.get(name) != expected.get(name)
        )
        raise RuntimeError(
            "released package sources changed without a version bump: "
            + ", ".join(changed)
        )


__all__ = [
    "ReleaseReceipt",
    "ReleaseReceiptPackage",
    "ReleaseReceiptSupplyChain",
    "check_release_source_immutability",
    "generate_release_receipt",
    "validate_release_receipt",
]
