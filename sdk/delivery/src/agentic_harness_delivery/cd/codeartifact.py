"""Build-once CodeArtifact publication and copy-promotion contracts."""

from __future__ import annotations

import base64
import email
import hashlib
import json
import os
import re
import subprocess
import tarfile
import tempfile
import tomllib
from collections.abc import Callable, Sequence
from dataclasses import asdict, dataclass
from datetime import UTC, datetime
from pathlib import Path
from typing import Any, Literal
from zipfile import ZipFile

from agentic_harness_delivery.cd.integrations.aws.kms_signing import (
    AwsKmsManifestVerifier,
    ManifestSignatureVerifier,
)
from agentic_harness_delivery.cd.integrations.aws.sessions import boto3_session_factory
from agentic_harness_delivery.ci.execution.credentials import (
    CredentialEnvironmentPolicy,
    isolated_environment,
)

_SHA256 = re.compile(r"^[0-9a-f]{64}$")
_VERSION = re.compile(r"^[A-Za-z0-9][A-Za-z0-9.!+_-]*$")
_PACKAGE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._-]*$")
_KMS_KEY_ARN = re.compile(
    r"^arn:(aws|aws-us-gov|aws-cn):kms:([a-z0-9-]+):([0-9]{12}):key/[A-Za-z0-9-]+$"
)
_GITHUB_OIDC_PROVIDER_ARN = re.compile(
    r"^arn:(aws|aws-us-gov|aws-cn):iam::([0-9]{12}):"
    r"oidc-provider/token\.actions\.githubusercontent\.com$"
)


@dataclass(frozen=True, slots=True)
class PackageRepositoryBinding:
    """Non-secret CodeArtifact stack outputs consumed by release tooling."""

    schema_version: str
    stack_name: str
    generated_at: str
    account_id: str
    region: str
    domain_name: str
    domain_arn: str
    domain_owner: str
    staging_repository_name: str
    staging_repository_arn: str
    release_repository_name: str
    release_repository_arn: str
    package_group_arn: str
    release_signing_key_arn: str
    publisher_role_arn: str
    promoter_role_arn: str
    reader_role_arn: str
    github_oidc_provider_arn: str
    github_actions_reader_role_arn: str
    consumer_codebuild_reader_role_arn: str
    audit_log_group_name: str
    audit_log_group_arn: str

    @classmethod
    def load(cls, path: Path) -> PackageRepositoryBinding:
        """Load a generated binding; never infer repository names from defaults."""

        if not path.is_file():
            raise RuntimeError(
                f"CodeArtifact deployment outputs are unavailable: {path}; deploy first"
            )
        raw = json.loads(path.read_text(encoding="utf-8"))
        if not isinstance(raw, dict):
            raise RuntimeError("CodeArtifact deployment binding must be a JSON object")
        binding = cls(**raw)
        binding.validate()
        return binding

    def validate(self) -> None:
        """Ensure the binding is complete and account/Region coherent."""

        if self.schema_version != "3":
            raise RuntimeError("unsupported CodeArtifact deployment binding schema")
        if not re.fullmatch(r"[0-9]{12}", self.account_id):
            raise RuntimeError("CodeArtifact deployment account is invalid")
        if self.domain_owner != self.account_id:
            raise RuntimeError("CodeArtifact domain owner does not match the stack account")
        regional_arns = (
            self.domain_arn,
            self.staging_repository_arn,
            self.release_repository_arn,
            self.package_group_arn,
            self.audit_log_group_arn,
        )
        for arn in regional_arns:
            if f":{self.region}:{self.account_id}:" not in arn:
                raise RuntimeError("CodeArtifact deployment binding crosses account or Region")
        for arn in (
            self.publisher_role_arn,
            self.promoter_role_arn,
            self.reader_role_arn,
            self.github_actions_reader_role_arn,
        ):
            if f":iam::{self.account_id}:role/" not in arn:
                raise RuntimeError("CodeArtifact operation role is not account-owned")
        if self.consumer_codebuild_reader_role_arn and (
            f":iam::{self.account_id}:role/" not in self.consumer_codebuild_reader_role_arn
        ):
            raise RuntimeError("CodeArtifact CodeBuild reader role is not account-owned")
        provider = _GITHUB_OIDC_PROVIDER_ARN.fullmatch(self.github_oidc_provider_arn)
        if provider is None or provider.group(2) != self.account_id:
            raise RuntimeError("GitHub OIDC provider must be account-owned")
        signing_key = _KMS_KEY_ARN.fullmatch(self.release_signing_key_arn)
        if (
            signing_key is None
            or signing_key.group(2) != self.region
            or signing_key.group(3) != self.account_id
        ):
            raise RuntimeError("release signing key must be an account-owned regional KMS key")
        if self.staging_repository_name == self.release_repository_name:
            raise RuntimeError("CodeArtifact staging and release repositories must differ")


@dataclass(frozen=True, slots=True)
class PackageAsset:
    """One immutable wheel or source distribution."""

    filename: str
    sha256: str
    size: int

    def validate(self) -> None:
        if Path(self.filename).name != self.filename:
            raise RuntimeError("candidate asset filename must not contain a path")
        if not self.filename.endswith((".whl", ".tar.gz")):
            raise RuntimeError(f"unsupported candidate asset: {self.filename}")
        if _SHA256.fullmatch(self.sha256) is None:
            raise RuntimeError(f"invalid SHA-256 for {self.filename}")
        if self.size <= 0:
            raise RuntimeError(f"candidate asset is empty: {self.filename}")


@dataclass(frozen=True, slots=True)
class PackageCandidate:
    """Exact assets for one coordinated distribution version."""

    name: str
    version: str
    assets: tuple[PackageAsset, ...]

    def validate(self) -> None:
        if _PACKAGE.fullmatch(self.name) is None:
            raise RuntimeError(f"invalid candidate package name: {self.name}")
        if _VERSION.fullmatch(self.version) is None:
            raise RuntimeError(f"invalid candidate package version: {self.version}")
        if len(self.assets) != 2:
            raise RuntimeError(f"{self.name} must contain one wheel and one source distribution")
        if len({asset.filename for asset in self.assets}) != len(self.assets):
            raise RuntimeError(f"{self.name} contains duplicate asset names")
        if sum(asset.filename.endswith(".whl") for asset in self.assets) != 1:
            raise RuntimeError(f"{self.name} must contain exactly one wheel")
        if sum(asset.filename.endswith(".tar.gz") for asset in self.assets) != 1:
            raise RuntimeError(f"{self.name} must contain exactly one source distribution")
        for asset in self.assets:
            asset.validate()


@dataclass(frozen=True, slots=True)
class PackageSourceFingerprint:
    """One signed distribution source fingerprint."""

    distribution: str
    sha256: str

    def validate(self) -> None:
        if _PACKAGE.fullmatch(self.distribution) is None:
            raise RuntimeError("candidate source fingerprint distribution is invalid")
        if _SHA256.fullmatch(self.sha256) is None:
            raise RuntimeError("candidate source fingerprint is not a SHA-256 digest")


@dataclass(frozen=True, slots=True)
class PackageSupplyChainEvidence:
    """Signed evidence binding one candidate to exact local release assets."""

    manifest_sha256: str
    hashes_sha256: str
    sbom_sha256: str
    signature_sha256: str
    signing_key_arn: str
    signing_algorithm: str
    source_repository: str
    source_revision: str
    source_fingerprints: tuple[PackageSourceFingerprint, ...]

    def validate(self) -> None:
        for label, digest in (
            ("manifest", self.manifest_sha256),
            ("hashes", self.hashes_sha256),
            ("SBOM", self.sbom_sha256),
            ("signature", self.signature_sha256),
        ):
            if _SHA256.fullmatch(digest) is None:
                raise RuntimeError(f"candidate {label} evidence is not a SHA-256 digest")
        if not self.signing_key_arn.startswith("arn:") or ":kms:" not in self.signing_key_arn:
            raise RuntimeError("candidate signing key is not a KMS ARN")
        if self.signing_algorithm not in {"ECDSA_SHA_256", "RSASSA_PSS_SHA_256"}:
            raise RuntimeError("candidate signing algorithm is unsupported")
        if re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9._-]{1,127}", self.source_repository) is None:
            raise RuntimeError("candidate source repository is invalid")
        if re.fullmatch(r"[0-9a-f]{40}", self.source_revision) is None:
            raise RuntimeError("candidate source revision is invalid")
        distributions: set[str] = set()
        for fingerprint in self.source_fingerprints:
            fingerprint.validate()
            if fingerprint.distribution in distributions:
                raise RuntimeError("candidate source fingerprints are invalid")
            distributions.add(fingerprint.distribution)


@dataclass(frozen=True, slots=True)
class PackageCandidateManifest:
    """Digest-bound release candidate shared by staging and release."""

    schema_version: str
    release_version: str
    created_at: str
    packages: tuple[PackageCandidate, ...]
    supply_chain: PackageSupplyChainEvidence

    @classmethod
    def load(cls, path: Path) -> PackageCandidateManifest:
        if not path.is_file():
            raise RuntimeError(f"package candidate manifest is unavailable: {path}")
        raw = json.loads(path.read_text(encoding="utf-8"))
        if not isinstance(raw, dict):
            raise RuntimeError("package candidate manifest must be a JSON object")
        packages = tuple(
            PackageCandidate(
                name=item["name"],
                version=item["version"],
                assets=tuple(PackageAsset(**asset) for asset in item["assets"]),
            )
            for item in raw.get("packages", ())
        )
        raw_supply_chain = raw.get("supply_chain")
        if not isinstance(raw_supply_chain, dict):
            raise RuntimeError("package candidate manifest has no signed supply-chain evidence")
        source_fingerprints = raw_supply_chain.get("source_fingerprints")
        if not isinstance(source_fingerprints, list):
            raise RuntimeError("package candidate manifest has no source fingerprints")
        manifest = cls(
            schema_version=str(raw.get("schema_version", "")),
            release_version=str(raw.get("release_version", "")),
            created_at=str(raw.get("created_at", "")),
            packages=packages,
            supply_chain=PackageSupplyChainEvidence(
                manifest_sha256=str(raw_supply_chain.get("manifest_sha256") or ""),
                hashes_sha256=str(raw_supply_chain.get("hashes_sha256") or ""),
                sbom_sha256=str(raw_supply_chain.get("sbom_sha256") or ""),
                signature_sha256=str(raw_supply_chain.get("signature_sha256") or ""),
                signing_key_arn=str(raw_supply_chain.get("signing_key_arn") or ""),
                signing_algorithm=str(raw_supply_chain.get("signing_algorithm") or ""),
                source_repository=str(raw_supply_chain.get("source_repository") or ""),
                source_revision=str(raw_supply_chain.get("source_revision") or ""),
                source_fingerprints=tuple(
                    PackageSourceFingerprint(**item) for item in source_fingerprints
                ),
            ),
        )
        manifest.validate()
        return manifest

    def validate(self) -> None:
        if self.schema_version != "3":
            raise RuntimeError("unsupported package candidate manifest schema")
        if not self.packages:
            raise RuntimeError("package candidate manifest is empty")
        if len({package.name for package in self.packages}) != len(self.packages):
            raise RuntimeError("package candidate manifest contains duplicate packages")
        self.supply_chain.validate()
        for package in self.packages:
            package.validate()
            if package.version != self.release_version:
                raise RuntimeError("all AIGP distributions must use one release version")
        if {item.distribution for item in self.supply_chain.source_fingerprints} != {
            package.name for package in self.packages
        }:
            raise RuntimeError(
                "candidate source fingerprints must cover every package exactly once"
            )

    def write(self, path: Path) -> Path:
        self.validate()
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(
            json.dumps(asdict(self), indent=2, sort_keys=True) + "\n",
            encoding="utf-8",
        )
        return path


@dataclass(frozen=True, slots=True)
class PackagePublicationPolicy:
    """Committed publication gate and topology."""

    publication_enabled: bool
    stack_name: str
    format: str
    deployment_outputs_path: Path
    candidate_manifest_path: Path
    publication_evidence_directory: Path
    promotion_evidence_directory: Path
    packages: tuple[str, ...]
    signature_required: bool
    signing_provider: str
    signing_key_arn: str
    signing_region: str
    allowed_signing_algorithms: tuple[str, ...]

    @classmethod
    def load(cls, repository_root: Path) -> PackagePublicationPolicy:
        publication_path = repository_root / "blueprints/release/codeartifact-publication.toml"
        topology_path = repository_root / "blueprints/release/package-topology.toml"
        publication = tomllib.loads(publication_path.read_text(encoding="utf-8"))
        topology = tomllib.loads(topology_path.read_text(encoding="utf-8"))
        publication_gate = publication.get("publication_enabled")
        topology_gate = topology.get("publication_enabled")
        if not isinstance(publication_gate, bool) or not isinstance(topology_gate, bool):
            raise RuntimeError("AIGP publication gates must be explicit booleans")
        if publication_gate is not topology_gate:
            raise RuntimeError("AIGP publication gates must match")
        enabled = publication_gate
        key_environment = str(publication.get("signing_key_arn_environment") or "")
        region_environment = str(publication.get("signing_region_environment") or "")
        policy = cls(
            publication_enabled=enabled,
            stack_name=str(publication["stack_name"]),
            format=str(publication["format"]),
            deployment_outputs_path=repository_root / str(publication["deployment_outputs_path"]),
            candidate_manifest_path=repository_root / str(publication["candidate_manifest_path"]),
            publication_evidence_directory=repository_root
            / str(publication["publication_evidence_directory"]),
            promotion_evidence_directory=repository_root
            / str(publication["promotion_evidence_directory"]),
            packages=tuple(str(item) for item in publication["packages"]),
            signature_required=bool(publication.get("signature_required")),
            signing_provider=str(publication.get("signing_provider") or ""),
            signing_key_arn=os.environ.get(key_environment, "").strip(),
            signing_region=os.environ.get(region_environment, "").strip(),
            allowed_signing_algorithms=tuple(
                str(item) for item in publication.get("allowed_signing_algorithms", ())
            ),
        )
        if policy.format != "pypi":
            raise RuntimeError("AIGP publication supports only the PyPI format")
        topology_packages = {
            str(item["name_template"]).format(
                distribution_prefix=str(topology["distribution_prefix"])
            )
            for item in topology["distributions"].values()
        }
        if set(policy.packages) != topology_packages:
            raise RuntimeError("CodeArtifact package policy does not match release topology")
        supply_chain = topology.get("supply_chain")
        if (
            not isinstance(supply_chain, dict)
            or supply_chain.get("artifacts_per_distribution") != ["wheel", "sdist"]
            or supply_chain.get("signature_required") is not True
            or supply_chain.get("signing_provider") != policy.signing_provider
            or supply_chain.get("candidate_binding") != "exact-assets"
            or supply_chain.get("promotion_mode") != "copy-exact-codeartifact-revision"
        ):
            raise RuntimeError("CodeArtifact policy does not match supply-chain topology")
        if policy.signing_provider != "aws-kms":
            raise RuntimeError("AIGP publication requires the aws-kms signing provider")
        if not policy.allowed_signing_algorithms:
            raise RuntimeError("AIGP publication has no allowed signing algorithms")
        return policy

    def require_publication(self) -> None:
        """Require two reviewed switches before any package mutation."""

        if not self.publication_enabled:
            raise RuntimeError(
                "AIGP publication is disabled; deploy and certify CodeArtifact, "
                "then enable both reviewed publication gates"
            )
        self.require_signed_publication()

    def require_signed_publication(self) -> None:
        """Require a concrete trusted key before signed evidence is consumed."""

        if not self.signature_required:
            raise RuntimeError("AIGP package publication requires detached signatures")
        if not self.signing_key_arn or not self.signing_region:
            raise RuntimeError("AIGP package signing key ARN and Region are not configured")


@dataclass(frozen=True, slots=True)
class PackageOperationEvidence:
    """Non-secret publish, promotion, or verification evidence."""

    schema_version: str
    operation: Literal["publish", "promote", "verify"]
    created_at: str
    account_id: str
    region: str
    domain: str
    repository: str
    release_version: str
    packages: tuple[dict[str, Any], ...]

    def write(self, path: Path) -> Path:
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(
            json.dumps(asdict(self), indent=2, sort_keys=True) + "\n",
            encoding="utf-8",
        )
        return path


def _package_metadata(path: Path) -> tuple[str, str]:
    if path.suffix == ".whl":
        with ZipFile(path) as archive:
            metadata_name = next(
                name for name in archive.namelist() if name.endswith(".dist-info/METADATA")
            )
            message = email.message_from_bytes(archive.read(metadata_name))
    elif path.name.endswith(".tar.gz"):
        with tarfile.open(path, "r:gz") as archive:
            member = next(item for item in archive.getmembers() if item.name.endswith("/PKG-INFO"))
            extracted = archive.extractfile(member)
            if extracted is None:
                raise RuntimeError(f"could not read metadata from {path.name}")
            message = email.message_from_binary_file(extracted)
    else:
        raise RuntimeError(f"unsupported package artifact: {path.name}")
    name = str(message["Name"] or "")
    version = str(message["Version"] or "")
    if not name or not version:
        raise RuntimeError(f"package metadata is incomplete in {path.name}")
    return name, version


def _canonical_json(value: object) -> bytes:
    return (json.dumps(value, sort_keys=True, separators=(",", ":")) + "\n").encode()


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


def _candidate_artifacts(packages: tuple[PackageCandidate, ...]) -> dict[str, dict[str, Any]]:
    return {
        asset.filename: {
            "distribution": package.name,
            "kind": "wheel" if asset.filename.endswith(".whl") else "sdist",
            "filename": asset.filename,
            "sha256": asset.sha256,
            "size": asset.size,
        }
        for package in packages
        for asset in package.assets
    }


def _verify_sbom_asset_binding(
    path: Path,
    *,
    expected_digest: str,
    release_version: str,
    expected_assets: dict[str, dict[str, Any]],
) -> None:
    content = path.read_bytes() if path.is_file() else b""
    if hashlib.sha256(content).hexdigest() != expected_digest:
        raise RuntimeError("publication SBOM digest does not match the signed manifest")
    sbom = _json_object(path, label="publication SBOM")
    components = sbom.get("components")
    if (
        sbom.get("bomFormat") != "CycloneDX"
        or sbom.get("specVersion") != "1.5"
        or not isinstance(components, list)
        or len(components) != len(expected_assets)
    ):
        raise RuntimeError("publication SBOM does not cover the candidate assets")
    covered: set[str] = set()
    for component in components:
        if not isinstance(component, dict):
            raise RuntimeError("publication SBOM component is invalid")
        properties = component.get("properties")
        hashes = component.get("hashes")
        if not isinstance(properties, list) or not isinstance(hashes, list):
            raise RuntimeError("publication SBOM component evidence is incomplete")
        values = {
            str(item.get("name")): str(item.get("value"))
            for item in properties
            if isinstance(item, dict)
        }
        filename = values.get("agentic:artifact:filename", "")
        expected = expected_assets.get(filename)
        digest = next(
            (
                str(item.get("content"))
                for item in hashes
                if isinstance(item, dict) and item.get("alg") == "SHA-256"
            ),
            "",
        )
        if (
            expected is None
            or component.get("name") != expected["distribution"]
            or component.get("version") != release_version
            or values.get("agentic:artifact:kind") != expected["kind"]
            or values.get("agentic:artifact:size") != str(expected["size"])
            or digest != expected["sha256"]
        ):
            raise RuntimeError("publication SBOM component does not match the candidate")
        covered.add(filename)
    if covered != set(expected_assets):
        raise RuntimeError("publication SBOM is missing candidate assets")


def _verify_publication_evidence(
    *,
    publication_directory: Path,
    release_version: str,
    packages: tuple[PackageCandidate, ...],
    verifier: ManifestSignatureVerifier,
    trusted_key_id: str,
    allowed_algorithms: tuple[str, ...],
) -> PackageSupplyChainEvidence:
    manifest_path = publication_directory / "release-manifest.json"
    manifest_bytes = manifest_path.read_bytes() if manifest_path.is_file() else b""
    manifest = _json_object(manifest_path, label="publication release manifest")
    if _canonical_json(manifest) != manifest_bytes:
        raise RuntimeError("publication release manifest is not canonical JSON")
    if manifest.get("schema_version") != "3" or manifest.get("release_version") != release_version:
        raise RuntimeError("publication release manifest does not match the candidate version")

    expected_assets = _candidate_artifacts(packages)
    raw_assets = manifest.get("artifacts")
    if not isinstance(raw_assets, list) or len(raw_assets) != len(expected_assets):
        raise RuntimeError("publication release manifest does not cover every candidate asset")
    manifest_assets: dict[str, dict[str, Any]] = {}
    for item in raw_assets:
        if not isinstance(item, dict):
            raise RuntimeError("publication release manifest asset is invalid")
        filename = str(item.get("filename") or "")
        if filename in manifest_assets or Path(filename).name != filename:
            raise RuntimeError("publication release manifest contains an invalid asset name")
        manifest_assets[filename] = item
    if manifest_assets != expected_assets:
        raise RuntimeError("publication release manifest assets do not match the candidate")

    asset_root = publication_directory.parent
    for filename, expected in expected_assets.items():
        path = asset_root / filename
        if not path.is_file():
            raise RuntimeError(f"signed candidate asset is unavailable: {path}")
        content = path.read_bytes()
        if (
            len(content) != expected["size"]
            or hashlib.sha256(content).hexdigest() != expected["sha256"]
        ):
            raise RuntimeError(f"signed candidate asset changed after certification: {filename}")

    evidence = manifest.get("evidence")
    if not isinstance(evidence, dict):
        raise RuntimeError("publication release manifest evidence is incomplete")
    for field in (
        "hashes_sha256",
        "public_api_sha256",
        "sbom_sha256",
        "version_source_sha256",
    ):
        if _SHA256.fullmatch(str(evidence.get(field) or "")) is None:
            raise RuntimeError(f"publication {field} evidence is invalid")
    raw_source_fingerprints = evidence.get("source_fingerprints")
    if not isinstance(raw_source_fingerprints, list):
        raise RuntimeError("publication source fingerprints are unavailable")
    try:
        source_fingerprints = tuple(
            PackageSourceFingerprint(**item) for item in raw_source_fingerprints
        )
    except (TypeError, ValueError) as exc:
        raise RuntimeError("publication source fingerprints are invalid") from exc
    if (
        tuple(sorted(source_fingerprints, key=lambda item: item.distribution))
        != source_fingerprints
        or {item.distribution for item in source_fingerprints}
        != {package.name for package in packages}
        or len(source_fingerprints) != len(packages)
    ):
        raise RuntimeError("publication source fingerprints do not cover the candidate")
    for fingerprint in source_fingerprints:
        fingerprint.validate()
    source_provenance = evidence.get("source_provenance")
    if not isinstance(source_provenance, dict):
        raise RuntimeError("publication repository provenance is unavailable")
    source_repository = str(source_provenance.get("repository") or "")
    source_revision = str(source_provenance.get("revision") or "")
    if (
        source_provenance.get("clean") is not True
        or re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9._-]{1,127}", source_repository) is None
        or re.fullmatch(r"[0-9a-f]{40}", source_revision) is None
    ):
        raise RuntimeError("publication repository provenance is invalid")

    expected_sums = "".join(
        f"{item['sha256']}  {filename}\n"
        for filename, item in sorted(
            expected_assets.items(),
            key=lambda pair: (pair[1]["distribution"], pair[1]["kind"]),
        )
    ).encode()
    sums_path = publication_directory / "SHA256SUMS"
    if not sums_path.is_file() or sums_path.read_bytes() != expected_sums:
        raise RuntimeError("publication SHA256SUMS does not exactly match the candidate")
    hashes_sha256 = hashlib.sha256(expected_sums).hexdigest()
    if hashes_sha256 != evidence["hashes_sha256"]:
        raise RuntimeError("publication SHA256SUMS digest does not match the signed manifest")
    sbom_sha256 = str(evidence["sbom_sha256"])
    _verify_sbom_asset_binding(
        publication_directory / "harness-artifacts.cdx.json",
        expected_digest=sbom_sha256,
        release_version=release_version,
        expected_assets=expected_assets,
    )

    manifest_sha256 = hashlib.sha256(manifest_bytes).hexdigest()
    request = _json_object(
        publication_directory / "signature-request.json",
        label="publication signature request",
    )
    if (
        request.get("schema_version") != "1"
        or request.get("payload") != manifest_path.name
        or request.get("payload_sha256") != manifest_sha256
        or request.get("signature_format") != "detached"
        or request.get("accepted_algorithms")
        != [
            "ECDSA_SHA_256",
            "RSASSA_PSS_SHA_256",
        ]
    ):
        raise RuntimeError("publication signature request is not bound to the manifest")

    signature_path = publication_directory / "release-manifest.signature.json"
    envelope = _json_object(signature_path, label="publication signature envelope")
    algorithm = str(envelope.get("algorithm") or "")
    key_id = str(envelope.get("key_id") or "")
    if (
        envelope.get("schema_version") != "1"
        or envelope.get("payload") != manifest_path.name
        or envelope.get("payload_sha256") != manifest_sha256
        or key_id != trusted_key_id
        or algorithm not in allowed_algorithms
        or algorithm not in request["accepted_algorithms"]
    ):
        raise RuntimeError("publication signature violates the trusted signing policy")
    try:
        signature = base64.b64decode(
            str(envelope.get("signature_b64") or ""),
            validate=True,
        )
    except (TypeError, ValueError) as exc:
        raise RuntimeError("publication signature is not valid base64") from exc
    if not signature:
        raise RuntimeError("publication signature is empty")
    verifier.verify(
        manifest_bytes,
        signature=signature,
        key_id=key_id,
        algorithm=algorithm,
    )
    return PackageSupplyChainEvidence(
        manifest_sha256=manifest_sha256,
        hashes_sha256=hashes_sha256,
        sbom_sha256=sbom_sha256,
        signature_sha256=hashlib.sha256(signature_path.read_bytes()).hexdigest(),
        signing_key_arn=key_id,
        signing_algorithm=algorithm,
        source_repository=source_repository,
        source_revision=source_revision,
        source_fingerprints=source_fingerprints,
    )


def create_candidate_manifest(
    artifacts_directory: Path,
    *,
    packages: Sequence[str],
    release_version: str,
    publication_directory: Path,
    verifier: ManifestSignatureVerifier,
    trusted_key_id: str,
    allowed_signing_algorithms: tuple[str, ...] = (
        "ECDSA_SHA_256",
        "RSASSA_PSS_SHA_256",
    ),
) -> PackageCandidateManifest:
    """Bind the candidate to the signed manifest's exact asset allow-list."""

    manifest = _json_object(
        publication_directory / "release-manifest.json",
        label="publication release manifest",
    )
    if manifest.get("schema_version") != "3" or manifest.get("release_version") != release_version:
        raise RuntimeError("publication release manifest does not match the candidate version")
    raw_assets = manifest.get("artifacts")
    if not isinstance(raw_assets, list) or not raw_assets:
        raise RuntimeError("publication release manifest contains no candidate assets")
    grouped: dict[str, list[PackageAsset]] = {name: [] for name in packages}
    for item in raw_assets:
        if not isinstance(item, dict):
            raise RuntimeError("publication release manifest asset is invalid")
        name = str(item.get("distribution") or "")
        filename = str(item.get("filename") or "")
        if name not in grouped or Path(filename).name != filename:
            raise RuntimeError("publication release manifest names an unexpected candidate asset")
        path = artifacts_directory / filename
        if not path.is_file():
            raise RuntimeError(f"signed candidate asset is unavailable: {path}")
        metadata_name, version = _package_metadata(path)
        if metadata_name != name:
            raise RuntimeError(f"{filename} package metadata does not match the signed manifest")
        if version != release_version:
            raise RuntimeError(f"{filename} does not use coordinated version {release_version}")
        grouped[name].append(
            PackageAsset(
                filename=filename,
                sha256=str(item.get("sha256") or ""),
                size=int(item.get("size") or 0),
            )
        )
    candidate_packages = tuple(
        PackageCandidate(
            name=name,
            version=release_version,
            assets=tuple(grouped[name]),
        )
        for name in packages
    )
    supply_chain = _verify_publication_evidence(
        publication_directory=publication_directory,
        release_version=release_version,
        packages=candidate_packages,
        verifier=verifier,
        trusted_key_id=trusted_key_id,
        allowed_algorithms=allowed_signing_algorithms,
    )
    candidate = PackageCandidateManifest(
        schema_version="3",
        release_version=release_version,
        created_at=datetime.now(UTC).isoformat(),
        packages=candidate_packages,
        supply_chain=supply_chain,
    )
    candidate.validate()
    return candidate


def _assumed_session(
    binding: PackageRepositoryBinding,
    *,
    operation: Literal["publish", "promote", "read"],
    session_factory: Callable[..., Any] | None = None,
):
    """Assume one exact operation role with source identity and a session tag."""

    if session_factory is None:
        session_factory = boto3_session_factory
    source = session_factory(region_name=binding.region)
    role_arn = {
        "publish": binding.publisher_role_arn,
        "promote": binding.promoter_role_arn,
        "read": binding.reader_role_arn,
    }[operation]
    response = source.client("sts").assume_role(
        RoleArn=role_arn,
        RoleSessionName=f"harness-package-{operation}",
        SourceIdentity={
            "publish": "harness-package-publisher",
            "promote": "harness-package-promoter",
            "read": "harness-package-reader",
        }[operation],
        Tags=[{"Key": "harness-operation", "Value": operation}],
        DurationSeconds=3600,
    )
    credentials = response["Credentials"]
    return session_factory(
        aws_access_key_id=credentials["AccessKeyId"],
        aws_secret_access_key=credentials["SecretAccessKey"],
        aws_session_token=credentials["SessionToken"],
        region_name=binding.region,
    )


def _remote_assets(
    client,
    *,
    binding: PackageRepositoryBinding,
    repository: str,
    package: PackageCandidate,
) -> tuple[dict[str, str], str] | None:
    """Return asset hashes and revision, or ``None`` when a version is absent."""

    try:
        description = client.describe_package_version(
            domain=binding.domain_name,
            domainOwner=binding.domain_owner,
            repository=repository,
            format="pypi",
            package=package.name,
            packageVersion=package.version,
        )
    except client.exceptions.ResourceNotFoundException:
        return None
    if description.get("packageVersion", {}).get("status") != "Published":
        raise RuntimeError(f"{package.name} {package.version} is not Published")
    revision = str(description["packageVersion"].get("revision", ""))
    if not revision:
        raise RuntimeError(f"{package.name} {package.version} has no immutable revision")
    hashes: dict[str, str] = {}
    paginator = client.get_paginator("list_package_version_assets")
    for page in paginator.paginate(
        domain=binding.domain_name,
        domainOwner=binding.domain_owner,
        repository=repository,
        format="pypi",
        package=package.name,
        packageVersion=package.version,
    ):
        for asset in page.get("assets", ()):
            sha256 = str((asset.get("hashes") or {}).get("SHA-256", ""))
            if not sha256:
                raise RuntimeError(f"{package.name} remote asset has no SHA-256")
            hashes[str(asset["name"])] = sha256.lower()
    return hashes, revision


def _expected_assets(package: PackageCandidate) -> dict[str, str]:
    return {asset.filename: asset.sha256 for asset in package.assets}


def _signature_verifier(
    policy: PackagePublicationPolicy,
    verifier: ManifestSignatureVerifier | None,
) -> ManifestSignatureVerifier:
    policy.require_signed_publication()
    return verifier or AwsKmsManifestVerifier(
        trusted_key_arn=policy.signing_key_arn,
        region_name=policy.signing_region,
        allowed_algorithms=policy.allowed_signing_algorithms,
    )


def _require_verified_candidate(
    *,
    policy: PackagePublicationPolicy,
    candidate: PackageCandidateManifest,
    verifier: ManifestSignatureVerifier | None,
) -> None:
    if tuple(package.name for package in candidate.packages) != policy.packages:
        raise RuntimeError("signed candidate package order does not match release policy")
    verified = _verify_publication_evidence(
        publication_directory=policy.publication_evidence_directory,
        release_version=candidate.release_version,
        packages=candidate.packages,
        verifier=_signature_verifier(policy, verifier),
        trusted_key_id=policy.signing_key_arn,
        allowed_algorithms=policy.allowed_signing_algorithms,
    )
    if verified != candidate.supply_chain:
        raise RuntimeError("candidate supply-chain evidence does not match signed publication")


def _require_local_asset(path: Path, asset: PackageAsset) -> None:
    if not path.is_file():
        raise RuntimeError(f"candidate artifact is unavailable: {path}")
    content = path.read_bytes()
    if len(content) != asset.size or hashlib.sha256(content).hexdigest() != asset.sha256:
        raise RuntimeError(f"candidate artifact changed after signing: {asset.filename}")


def _verify_remote_package(
    client,
    *,
    binding: PackageRepositoryBinding,
    repository: str,
    package: PackageCandidate,
) -> str:
    remote = _remote_assets(
        client,
        binding=binding,
        repository=repository,
        package=package,
    )
    if remote is None:
        raise RuntimeError(f"{package.name} {package.version} is absent from {repository}")
    hashes, revision = remote
    if hashes != _expected_assets(package):
        raise RuntimeError(
            f"{package.name} {package.version} in {repository} does not match the candidate"
        )
    return revision


def _publication_environment(*, endpoint: str, token: str, home: str) -> dict[str, str]:
    """Return a hermetic child environment containing only the publish credential."""

    environment = isolated_environment(
        CredentialEnvironmentPolicy(),
        mode="none",
        source=os.environ,
        hermetic_home=home,
    )
    environment.update(
        {
            "UV_PUBLISH_URL": endpoint,
            "UV_PUBLISH_USERNAME": "aws",
            "UV_PUBLISH_PASSWORD": token,
            "UV_PUBLISH_NO_ATTESTATIONS": "true",
        }
    )
    return environment


def publish_candidate(
    repository_root: Path,
    *,
    artifacts_directory: Path,
    policy: PackagePublicationPolicy,
    binding: PackageRepositoryBinding,
    candidate: PackageCandidateManifest,
    evidence_path: Path,
    session_factory: Callable[..., Any] | None = None,
    command_runner: Callable[..., Any] = subprocess.run,
    signature_verifier: ManifestSignatureVerifier | None = None,
) -> PackageOperationEvidence:
    """Publish missing candidate assets into staging and verify exact hashes."""

    policy.require_publication()
    candidate.validate()
    _require_verified_candidate(
        policy=policy,
        candidate=candidate,
        verifier=signature_verifier,
    )
    session = _assumed_session(
        binding,
        operation="publish",
        session_factory=session_factory,
    )
    client = session.client("codeartifact")
    endpoint = client.get_repository_endpoint(
        domain=binding.domain_name,
        domainOwner=binding.domain_owner,
        repository=binding.staging_repository_name,
        format="pypi",
        endpointType="dualstack",
    )["repositoryEndpoint"]
    token = client.get_authorization_token(
        domain=binding.domain_name,
        domainOwner=binding.domain_owner,
        durationSeconds=0,
    )["authorizationToken"]
    evidence_packages: list[dict[str, Any]] = []
    for package in candidate.packages:
        remote = _remote_assets(
            client,
            binding=binding,
            repository=binding.staging_repository_name,
            package=package,
        )
        existing = {} if remote is None else remote[0]
        unexpected = set(existing) - set(_expected_assets(package))
        mismatched = {
            name
            for name, digest in existing.items()
            if _expected_assets(package).get(name) != digest
        }
        if unexpected or mismatched:
            raise RuntimeError(
                f"staging already contains a conflicting {package.name} {package.version}"
            )
        missing: list[Path] = []
        for asset in package.assets:
            path = artifacts_directory / asset.filename
            _require_local_asset(path, asset)
            if asset.filename not in existing:
                missing.append(path)
        if missing:
            with tempfile.TemporaryDirectory(prefix="harness-publication-home-") as home:
                command_runner(
                    [
                        "uv",
                        "publish",
                        "--no-progress",
                        *(str(path) for path in missing),
                    ],
                    cwd=repository_root,
                    env=_publication_environment(
                        endpoint=endpoint,
                        token=token,
                        home=home,
                    ),
                    check=True,
                )
        revision = _verify_remote_package(
            client,
            binding=binding,
            repository=binding.staging_repository_name,
            package=package,
        )
        evidence_packages.append(
            {
                "name": package.name,
                "version": package.version,
                "revision": revision,
                "assets": _expected_assets(package),
            }
        )
    evidence = PackageOperationEvidence(
        schema_version="1",
        operation="publish",
        created_at=datetime.now(UTC).isoformat(),
        account_id=binding.account_id,
        region=binding.region,
        domain=binding.domain_name,
        repository=binding.staging_repository_name,
        release_version=candidate.release_version,
        packages=tuple(evidence_packages),
    )
    evidence.write(evidence_path)
    return evidence


def promote_candidate(
    *,
    policy: PackagePublicationPolicy,
    binding: PackageRepositoryBinding,
    candidate: PackageCandidateManifest,
    evidence_path: Path,
    session_factory: Callable[..., Any] | None = None,
    signature_verifier: ManifestSignatureVerifier | None = None,
) -> PackageOperationEvidence:
    """Copy exact staged revisions into release without rebuilding or overwriting."""

    policy.require_publication()
    candidate.validate()
    _require_verified_candidate(
        policy=policy,
        candidate=candidate,
        verifier=signature_verifier,
    )
    session = _assumed_session(
        binding,
        operation="promote",
        session_factory=session_factory,
    )
    client = session.client("codeartifact")
    evidence_packages: list[dict[str, Any]] = []
    for package in candidate.packages:
        staging_revision = _verify_remote_package(
            client,
            binding=binding,
            repository=binding.staging_repository_name,
            package=package,
        )
        release = _remote_assets(
            client,
            binding=binding,
            repository=binding.release_repository_name,
            package=package,
        )
        if release is None:
            response = client.copy_package_versions(
                domain=binding.domain_name,
                domainOwner=binding.domain_owner,
                sourceRepository=binding.staging_repository_name,
                destinationRepository=binding.release_repository_name,
                format="pypi",
                package=package.name,
                versionRevisions={package.version: staging_revision},
                allowOverwrite=False,
                includeFromUpstream=False,
            )
            if response.get("failedVersions"):
                raise RuntimeError(
                    f"CodeArtifact failed to promote {package.name}: {response['failedVersions']}"
                )
            if package.version not in response.get("successfulVersions", {}):
                raise RuntimeError(f"CodeArtifact did not confirm promotion of {package.name}")
        release_revision = _verify_remote_package(
            client,
            binding=binding,
            repository=binding.release_repository_name,
            package=package,
        )
        evidence_packages.append(
            {
                "name": package.name,
                "version": package.version,
                "staging_revision": staging_revision,
                "release_revision": release_revision,
                "assets": _expected_assets(package),
            }
        )
    evidence = PackageOperationEvidence(
        schema_version="1",
        operation="promote",
        created_at=datetime.now(UTC).isoformat(),
        account_id=binding.account_id,
        region=binding.region,
        domain=binding.domain_name,
        repository=binding.release_repository_name,
        release_version=candidate.release_version,
        packages=tuple(evidence_packages),
    )
    evidence.write(evidence_path)
    return evidence


def verify_release_candidate(
    *,
    policy: PackagePublicationPolicy,
    binding: PackageRepositoryBinding,
    candidate: PackageCandidateManifest,
    evidence_path: Path,
    session_factory: Callable[..., Any] | None = None,
    signature_verifier: ManifestSignatureVerifier | None = None,
) -> PackageOperationEvidence:
    """Verify promoted assets using the read-only consumer role."""

    candidate.validate()
    _require_verified_candidate(
        policy=policy,
        candidate=candidate,
        verifier=signature_verifier,
    )
    session = _assumed_session(
        binding,
        operation="read",
        session_factory=session_factory,
    )
    client = session.client("codeartifact")
    packages = tuple(
        {
            "name": package.name,
            "version": package.version,
            "release_revision": _verify_remote_package(
                client,
                binding=binding,
                repository=binding.release_repository_name,
                package=package,
            ),
            "assets": _expected_assets(package),
        }
        for package in candidate.packages
    )
    evidence = PackageOperationEvidence(
        schema_version="1",
        operation="verify",
        created_at=datetime.now(UTC).isoformat(),
        account_id=binding.account_id,
        region=binding.region,
        domain=binding.domain_name,
        repository=binding.release_repository_name,
        release_version=candidate.release_version,
        packages=packages,
    )
    evidence.write(evidence_path)
    return evidence


__all__ = [
    "PackageAsset",
    "PackageCandidate",
    "PackageCandidateManifest",
    "PackageOperationEvidence",
    "PackagePublicationPolicy",
    "PackageRepositoryBinding",
    "PackageSourceFingerprint",
    "PackageSupplyChainEvidence",
    "create_candidate_manifest",
    "promote_candidate",
    "publish_candidate",
    "verify_release_candidate",
]
