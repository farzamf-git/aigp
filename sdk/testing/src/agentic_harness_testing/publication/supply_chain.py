"""Deterministic package hashes, CycloneDX SBOM, and detached-signature envelopes."""

from __future__ import annotations

import base64
import hashlib
import json
import re
import uuid
from dataclasses import asdict, dataclass
from pathlib import Path
from typing import Protocol

from agentic_harness_testing.publication.provenance import RepositoryProvenance
from agentic_harness_testing.publication.source_fingerprints import (
    DistributionSourceFingerprint,
)

_SHA256 = frozenset("0123456789abcdef")
_ACCEPTED_ALGORITHMS = (
    "ECDSA_SHA_256",
    "RSASSA_PSS_SHA_256",
)


@dataclass(frozen=True, slots=True)
class ArtifactRecord:
    """One immutable publication artifact."""

    distribution: str
    kind: str
    filename: str
    sha256: str
    size: int


class ManifestSigner(Protocol):
    """Injectable detached signer for exact canonical manifest bytes."""

    @property
    def algorithm(self) -> str: ...

    @property
    def key_id(self) -> str: ...

    def sign(self, payload: bytes) -> bytes:
        """Return a detached signature over the exact canonical manifest bytes."""


@dataclass(frozen=True, slots=True)
class PublicationBundle:
    """Generated publication evidence paths and signing state."""

    hashes: str
    sbom: str
    manifest: str
    signature_request: str
    signature: str | None
    signed: bool


@dataclass(frozen=True, slots=True)
class VerifiedPublicationBundle:
    """Cryptographically verified evidence bound to exact local candidate assets."""

    release_version: str
    artifacts: tuple[ArtifactRecord, ...]
    manifest_sha256: str
    hashes_sha256: str
    sbom_sha256: str
    signature_sha256: str
    signing_key_id: str
    signing_algorithm: str
    source_provenance: RepositoryProvenance
    source_fingerprints: tuple[DistributionSourceFingerprint, ...]


@dataclass(frozen=True, slots=True)
class ValidatedPublicationBundle:
    """Structurally validated release evidence before detached signing."""

    release_version: str
    artifacts: tuple[ArtifactRecord, ...]
    manifest_sha256: str
    hashes_sha256: str
    sbom_sha256: str
    manifest_bytes: bytes
    source_provenance: RepositoryProvenance
    source_fingerprints: tuple[DistributionSourceFingerprint, ...]


class ManifestSignatureVerifier(Protocol):
    """Verify a detached signature against one trusted signing identity."""

    def verify(
        self,
        payload: bytes,
        *,
        signature: bytes,
        key_id: str,
        algorithm: str,
    ) -> None:
        """Raise unless the exact payload has a valid trusted signature."""


def _canonical_json(value: object) -> bytes:
    return (json.dumps(value, sort_keys=True, separators=(",", ":")) + "\n").encode()


def _sha256(content: bytes) -> str:
    return hashlib.sha256(content).hexdigest()


def _require_sha256(value: object, *, label: str) -> str:
    digest = str(value)
    if len(digest) != 64 or any(character not in _SHA256 for character in digest):
        raise RuntimeError(f"{label} is not a lowercase SHA-256 digest")
    return digest


def artifact_record(path: Path, *, distribution: str, kind: str) -> ArtifactRecord:
    """Hash one artifact without trusting its filename or build metadata."""

    content = path.read_bytes()
    return ArtifactRecord(
        distribution=distribution,
        kind=kind,
        filename=path.name,
        sha256=_sha256(content),
        size=len(content),
    )


def _write_sbom(
    output: Path,
    *,
    release_version: str,
    artifacts: tuple[ArtifactRecord, ...],
) -> Path:
    components = [
        {
            "type": "library",
            "bom-ref": f"pkg:pypi/{record.distribution}@{release_version}?artifact={record.kind}",
            "name": record.distribution,
            "version": release_version,
            "purl": f"pkg:pypi/{record.distribution}@{release_version}",
            "hashes": [{"alg": "SHA-256", "content": record.sha256}],
            "properties": [
                {"name": "agentic:artifact:filename", "value": record.filename},
                {"name": "agentic:artifact:kind", "value": record.kind},
                {"name": "agentic:artifact:size", "value": str(record.size)},
            ],
        }
        for record in artifacts
    ]
    identity = "|".join(record.sha256 for record in artifacts)
    sbom = {
        "bomFormat": "CycloneDX",
        "specVersion": "1.5",
        "serialNumber": f"urn:uuid:{uuid.uuid5(uuid.NAMESPACE_URL, identity)}",
        "version": 1,
        "metadata": {
            "component": {
                "type": "application",
                "name": "aigp-agentic-harness-release",
                "version": release_version,
            }
        },
        "components": components,
    }
    path = output / "harness-artifacts.cdx.json"
    path.write_bytes(_canonical_json(sbom))
    return path


def generate_publication_bundle(
    output: Path,
    *,
    release_version: str,
    artifacts: tuple[ArtifactRecord, ...],
    public_api_sha256: str,
    version_source_sha256: str,
    source_provenance: RepositoryProvenance,
    source_fingerprints: tuple[DistributionSourceFingerprint, ...],
    signer: ManifestSigner | None = None,
) -> PublicationBundle:
    """Generate deterministic package evidence and optionally sign its manifest."""

    output.mkdir(parents=True, exist_ok=True)
    ordered = tuple(sorted(artifacts, key=lambda item: (item.distribution, item.kind)))
    if not ordered:
        raise RuntimeError("publication bundle requires at least one artifact")
    filenames = [item.filename for item in ordered]
    if len(set(filenames)) != len(filenames):
        raise RuntimeError("publication artifact filenames must be globally unique")
    for item in ordered:
        if Path(item.filename).name != item.filename or item.size <= 0:
            raise RuntimeError(f"invalid publication artifact record: {item.filename}")
        _require_sha256(item.sha256, label=f"{item.filename} digest")
    expected_distributions = {item.distribution for item in ordered}
    if (
        {item.distribution for item in source_fingerprints} != expected_distributions
        or len(source_fingerprints) != len(expected_distributions)
    ):
        raise RuntimeError("source fingerprints must cover every distribution exactly once")
    for item in source_fingerprints:
        _require_sha256(item.sha256, label=f"{item.distribution} source fingerprint")
    hashes_path = output / "SHA256SUMS"
    hashes_bytes = "".join(f"{item.sha256}  {item.filename}\n" for item in ordered).encode()
    hashes_path.write_bytes(hashes_bytes)
    sbom_path = _write_sbom(output, release_version=release_version, artifacts=ordered)
    hashes_digest = _sha256(hashes_bytes)
    sbom_digest = _sha256(sbom_path.read_bytes())
    if not source_provenance.clean:
        raise RuntimeError("release source provenance must attest a clean tree")
    if not source_provenance.repository or len(source_provenance.revision) != 40:
        raise RuntimeError("release source provenance is incomplete")
    manifest = {
        "schema_version": "3",
        "release_version": release_version,
        "artifacts": [asdict(item) for item in ordered],
        "evidence": {
            "hashes_sha256": hashes_digest,
            "public_api_sha256": public_api_sha256,
            "sbom_sha256": sbom_digest,
            "version_source_sha256": version_source_sha256,
            "source_provenance": asdict(source_provenance),
            "source_fingerprints": [
                asdict(item)
                for item in sorted(
                    source_fingerprints,
                    key=lambda fingerprint: fingerprint.distribution,
                )
            ],
        },
    }
    manifest_path = output / "release-manifest.json"
    manifest_bytes = _canonical_json(manifest)
    manifest_path.write_bytes(manifest_bytes)
    manifest_digest = _sha256(manifest_bytes)
    request = {
        "schema_version": "1",
        "payload": manifest_path.name,
        "payload_sha256": manifest_digest,
        "signature_format": "detached",
        "accepted_algorithms": list(_ACCEPTED_ALGORITHMS),
    }
    request_path = output / "signature-request.json"
    request_path.write_bytes(_canonical_json(request))

    signature_name: str | None = None
    if signer is not None:
        if signer.algorithm not in _ACCEPTED_ALGORITHMS or not signer.key_id:
            raise RuntimeError("release signer violates the accepted signing policy")
        signature = signer.sign(manifest_bytes)
        if not signature:
            raise RuntimeError("release signer returned an empty detached signature")
        envelope = {
            "schema_version": "1",
            "algorithm": signer.algorithm,
            "key_id": signer.key_id,
            "payload": manifest_path.name,
            "payload_sha256": manifest_digest,
            "signature_b64": base64.b64encode(signature).decode("ascii"),
        }
        signature_path = output / "release-manifest.signature.json"
        signature_path.write_bytes(_canonical_json(envelope))
        signature_name = signature_path.name

    return PublicationBundle(
        hashes=hashes_path.name,
        sbom=sbom_path.name,
        manifest=manifest_path.name,
        signature_request=request_path.name,
        signature=signature_name,
        signed=signer is not None,
    )


def _load_json(path: Path, *, label: str) -> dict[str, object]:
    if not path.is_file():
        raise RuntimeError(f"{label} is unavailable: {path}")
    try:
        value = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, UnicodeDecodeError, json.JSONDecodeError) as exc:
        raise RuntimeError(f"{label} is not valid JSON") from exc
    if not isinstance(value, dict):
        raise RuntimeError(f"{label} must be a JSON object")
    return value


def _manifest_artifacts(
    publication_directory: Path,
    manifest: dict[str, object],
) -> tuple[ArtifactRecord, ...]:
    raw_artifacts = manifest.get("artifacts")
    if not isinstance(raw_artifacts, list) or not raw_artifacts:
        raise RuntimeError("release manifest contains no artifacts")
    try:
        artifacts = tuple(ArtifactRecord(**item) for item in raw_artifacts)
    except (TypeError, ValueError) as exc:
        raise RuntimeError("release manifest artifact records are invalid") from exc
    ordered = tuple(sorted(artifacts, key=lambda item: (item.distribution, item.kind)))
    if artifacts != ordered:
        raise RuntimeError("release manifest artifacts are not canonically ordered")
    if len({item.filename for item in artifacts}) != len(artifacts):
        raise RuntimeError("release manifest contains duplicate artifact filenames")
    asset_root = publication_directory.parent
    for record in artifacts:
        if Path(record.filename).name != record.filename or record.size <= 0:
            raise RuntimeError(f"invalid release artifact record: {record.filename}")
        _require_sha256(record.sha256, label=f"{record.filename} digest")
        path = asset_root / record.filename
        if not path.is_file():
            raise RuntimeError(f"release artifact is unavailable: {path}")
        content = path.read_bytes()
        if len(content) != record.size or _sha256(content) != record.sha256:
            raise RuntimeError(
                f"release artifact does not match signed evidence: {record.filename}"
            )
    return artifacts


def _verify_sbom(
    publication_directory: Path,
    *,
    release_version: str,
    artifacts: tuple[ArtifactRecord, ...],
    expected_digest: str,
) -> None:
    path = publication_directory / "harness-artifacts.cdx.json"
    content = path.read_bytes() if path.is_file() else b""
    if _sha256(content) != expected_digest:
        raise RuntimeError("CycloneDX SBOM digest does not match the release manifest")
    sbom = _load_json(path, label="CycloneDX SBOM")
    if sbom.get("bomFormat") != "CycloneDX" or sbom.get("specVersion") != "1.5":
        raise RuntimeError("release SBOM is not the required CycloneDX 1.5 document")
    components = sbom.get("components")
    if not isinstance(components, list) or len(components) != len(artifacts):
        raise RuntimeError("release SBOM does not cover every candidate artifact")
    expected = {
        (
            item.distribution,
            item.kind,
            item.filename,
            item.sha256,
            str(item.size),
            release_version,
        )
        for item in artifacts
    }
    actual: set[tuple[str, str, str, str, str, str]] = set()
    for component in components:
        if not isinstance(component, dict):
            raise RuntimeError("release SBOM component is invalid")
        hashes = component.get("hashes")
        properties = component.get("properties")
        if not isinstance(hashes, list) or not isinstance(properties, list):
            raise RuntimeError("release SBOM component evidence is incomplete")
        digest = next(
            (
                str(item.get("content"))
                for item in hashes
                if isinstance(item, dict) and item.get("alg") == "SHA-256"
            ),
            "",
        )
        values = {
            str(item.get("name")): str(item.get("value"))
            for item in properties
            if isinstance(item, dict)
        }
        actual.add(
            (
                str(component.get("name")),
                values.get("agentic:artifact:kind", ""),
                values.get("agentic:artifact:filename", ""),
                digest,
                values.get("agentic:artifact:size", ""),
                str(component.get("version")),
            )
        )
    if actual != expected:
        raise RuntimeError("release SBOM components do not match the candidate assets")


def validate_publication_bundle(
    publication_directory: Path,
) -> ValidatedPublicationBundle:
    """Validate local assets and deterministic unsigned publication evidence."""

    manifest_path = publication_directory / "release-manifest.json"
    manifest_bytes = manifest_path.read_bytes() if manifest_path.is_file() else b""
    manifest = _load_json(manifest_path, label="release manifest")
    if manifest.get("schema_version") != "3":
        raise RuntimeError("unsupported release manifest schema")
    if _canonical_json(manifest) != manifest_bytes:
        raise RuntimeError("release manifest is not canonical JSON")
    release_version = str(manifest.get("release_version") or "")
    if not release_version:
        raise RuntimeError("release manifest version is empty")
    artifacts = _manifest_artifacts(publication_directory, manifest)
    evidence = manifest.get("evidence")
    if not isinstance(evidence, dict):
        raise RuntimeError("release manifest evidence is incomplete")
    for field in (
        "hashes_sha256",
        "public_api_sha256",
        "sbom_sha256",
        "version_source_sha256",
    ):
        _require_sha256(evidence.get(field), label=f"{field} evidence")
    raw_provenance = evidence.get("source_provenance")
    if not isinstance(raw_provenance, dict):
        raise RuntimeError("release manifest has no repository provenance")
    try:
        source_provenance = RepositoryProvenance(**raw_provenance)
    except (TypeError, ValueError) as error:
        raise RuntimeError("release repository provenance is invalid") from error
    if (
        not source_provenance.clean
        or re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9._-]{1,127}", source_provenance.repository)
        is None
        or re.fullmatch(r"[0-9a-f]{40}", source_provenance.revision) is None
    ):
        raise RuntimeError("release repository provenance is invalid")
    raw_source_fingerprints = evidence.get("source_fingerprints")
    if not isinstance(raw_source_fingerprints, list) or not raw_source_fingerprints:
        raise RuntimeError("release manifest has no source fingerprints")
    try:
        source_fingerprints = tuple(
            DistributionSourceFingerprint(**item) for item in raw_source_fingerprints
        )
    except (TypeError, ValueError) as exc:
        raise RuntimeError("release source fingerprints are invalid") from exc
    expected_distributions = {artifact.distribution for artifact in artifacts}
    if (
        tuple(
            sorted(
                source_fingerprints,
                key=lambda fingerprint: fingerprint.distribution,
            )
        )
        != source_fingerprints
        or {item.distribution for item in source_fingerprints} != expected_distributions
        or len(source_fingerprints) != len(expected_distributions)
    ):
        raise RuntimeError("release source fingerprints do not cover the artifacts exactly")
    for item in source_fingerprints:
        _require_sha256(item.sha256, label=f"{item.distribution} source fingerprint")

    hashes_path = publication_directory / "SHA256SUMS"
    expected_hashes = "".join(f"{item.sha256}  {item.filename}\n" for item in artifacts).encode()
    if not hashes_path.is_file() or hashes_path.read_bytes() != expected_hashes:
        raise RuntimeError("SHA256SUMS does not exactly match the release manifest")
    hashes_sha256 = _require_sha256(
        evidence.get("hashes_sha256"),
        label="SHA256SUMS evidence",
    )
    if _sha256(expected_hashes) != hashes_sha256:
        raise RuntimeError("SHA256SUMS digest does not match the release manifest")
    sbom_sha256 = _require_sha256(evidence.get("sbom_sha256"), label="SBOM evidence")
    _verify_sbom(
        publication_directory,
        release_version=release_version,
        artifacts=artifacts,
        expected_digest=sbom_sha256,
    )

    manifest_sha256 = _sha256(manifest_bytes)
    request = _load_json(
        publication_directory / "signature-request.json",
        label="signature request",
    )
    if (
        request.get("schema_version") != "1"
        or request.get("payload") != manifest_path.name
        or request.get("payload_sha256") != manifest_sha256
        or request.get("signature_format") != "detached"
        or request.get("accepted_algorithms") != list(_ACCEPTED_ALGORITHMS)
    ):
        raise RuntimeError("signature request is not bound to the exact release manifest")
    return ValidatedPublicationBundle(
        release_version=release_version,
        artifacts=artifacts,
        manifest_sha256=manifest_sha256,
        hashes_sha256=hashes_sha256,
        sbom_sha256=sbom_sha256,
        manifest_bytes=manifest_bytes,
        source_provenance=source_provenance,
        source_fingerprints=source_fingerprints,
    )


def verify_publication_bundle(
    publication_directory: Path,
    *,
    verifier: ManifestSignatureVerifier,
    trusted_key_id: str,
    allowed_algorithms: tuple[str, ...] = _ACCEPTED_ALGORITHMS,
) -> VerifiedPublicationBundle:
    """Verify files, hashes, SBOM, manifest, and detached signature as one unit."""

    validated = validate_publication_bundle(publication_directory)
    manifest_path = publication_directory / "release-manifest.json"
    manifest_sha256 = validated.manifest_sha256
    manifest_bytes = validated.manifest_bytes
    request = _load_json(
        publication_directory / "signature-request.json",
        label="signature request",
    )

    signature_path = publication_directory / "release-manifest.signature.json"
    envelope = _load_json(signature_path, label="release signature envelope")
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
        raise RuntimeError("release signature envelope violates the trusted signing policy")
    try:
        signature = base64.b64decode(
            str(envelope.get("signature_b64") or ""),
            validate=True,
        )
    except (ValueError, TypeError) as exc:
        raise RuntimeError("release signature is not valid base64") from exc
    if not signature:
        raise RuntimeError("release signature is empty")
    verifier.verify(
        manifest_bytes,
        signature=signature,
        key_id=key_id,
        algorithm=algorithm,
    )
    return VerifiedPublicationBundle(
        release_version=validated.release_version,
        artifacts=validated.artifacts,
        manifest_sha256=manifest_sha256,
        hashes_sha256=validated.hashes_sha256,
        sbom_sha256=validated.sbom_sha256,
        signature_sha256=_sha256(signature_path.read_bytes()),
        signing_key_id=key_id,
        signing_algorithm=algorithm,
        source_provenance=validated.source_provenance,
        source_fingerprints=validated.source_fingerprints,
    )


__all__ = [
    "ArtifactRecord",
    "ManifestSignatureVerifier",
    "ManifestSigner",
    "PublicationBundle",
    "DistributionSourceFingerprint",
    "ValidatedPublicationBundle",
    "VerifiedPublicationBundle",
    "artifact_record",
    "generate_publication_bundle",
    "validate_publication_bundle",
    "verify_publication_bundle",
]
