"""Build consumer-verifiable attestations from terminal AIGP release evidence."""

from __future__ import annotations

import base64
import hashlib
import json
import re
from dataclasses import asdict, dataclass
from pathlib import Path
from typing import Any

from agentic_harness_delivery.cd.integrations.aws import ManifestSigner
from agentic_harness_testing.publication.receipts import (
    ReleaseReceiptPackage,
    validate_release_receipt,
)

_SHA256 = re.compile(r"^[0-9a-f]{64}$")
_SIGNING_ALGORITHMS = frozenset({"ECDSA_SHA_256", "RSASSA_PSS_SHA_256"})
_TOP_LEVEL_FIELDS = frozenset(
    {
        "schema_version",
        "release_version",
        "published_at",
        "packages",
        "publication",
        "release_binding",
    }
)
_PUBLICATION_FIELDS = frozenset({"manifest", "signature"})
_RELEASE_BINDING_FIELDS = frozenset({"payload", "signature"})
_SIGNATURE_FIELDS = frozenset(
    {"schema_version", "algorithm", "payload", "payload_sha256", "signature_b64"}
)
_RELEASE_SIGNATURE_FIELDS = _SIGNATURE_FIELDS | {"public_key_spki_sha256"}


@dataclass(frozen=True, slots=True)
class ConsumerReleaseSignature:
    """Detached signature data with the trust anchor supplied by the consumer."""

    schema_version: str
    algorithm: str
    payload: str
    payload_sha256: str
    signature_b64: str

    def bytes(self) -> bytes:
        """Decode the detached signature or fail closed."""

        try:
            signature = base64.b64decode(self.signature_b64, validate=True)
        except (TypeError, ValueError) as exc:
            raise RuntimeError("consumer release signature is not valid base64") from exc
        if not signature:
            raise RuntimeError("consumer release signature is empty")
        return signature


@dataclass(frozen=True, slots=True)
class ConsumerReleaseAttestation:
    """Portable proof linking signed assets to exact CodeArtifact revisions."""

    schema_version: str
    release_version: str
    published_at: str
    packages: tuple[ReleaseReceiptPackage, ...]
    manifest: dict[str, Any]
    manifest_bytes: bytes
    signature: ConsumerReleaseSignature
    release_binding: dict[str, Any]
    release_binding_bytes: bytes
    release_binding_signature: ConsumerReleaseSignature
    public_key_spki_sha256: str

    def document(self) -> dict[str, Any]:
        """Return the canonical portable representation."""

        return {
            "schema_version": self.schema_version,
            "release_version": self.release_version,
            "published_at": self.published_at,
            "packages": [asdict(package) for package in self.packages],
            "publication": {
                "manifest": self.manifest,
                "signature": asdict(self.signature),
            },
            "release_binding": {
                "payload": self.release_binding,
                "signature": {
                    **asdict(self.release_binding_signature),
                    "public_key_spki_sha256": self.public_key_spki_sha256,
                },
            },
        }


def _canonical_json(value: object) -> bytes:
    return (json.dumps(value, sort_keys=True, separators=(",", ":")) + "\n").encode()


def _pretty_json(value: object) -> bytes:
    return (json.dumps(value, indent=2, sort_keys=True) + "\n").encode()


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


def _asset_map(manifest: dict[str, Any]) -> dict[str, dict[str, str]]:
    assets = manifest.get("artifacts")
    if not isinstance(assets, list) or not assets:
        raise RuntimeError("signed publication manifest contains no artifacts")
    grouped: dict[str, dict[str, str]] = {}
    for item in assets:
        if not isinstance(item, dict):
            raise RuntimeError("signed publication manifest artifact is invalid")
        distribution = str(item.get("distribution") or "")
        filename = str(item.get("filename") or "")
        digest = str(item.get("sha256") or "")
        if (
            not distribution
            or Path(filename).name != filename
            or _SHA256.fullmatch(digest) is None
            or filename in grouped.setdefault(distribution, {})
        ):
            raise RuntimeError("signed publication manifest artifact is invalid")
        grouped[distribution][filename] = digest
    return grouped


def _validate_attestation_document(document: dict[str, Any]) -> ConsumerReleaseAttestation:
    if set(document) != _TOP_LEVEL_FIELDS or document.get("schema_version") != "2":
        raise RuntimeError("unsupported consumer release attestation schema")
    raw_publication = document.get("publication")
    raw_release_binding = document.get("release_binding")
    raw_packages = document.get("packages")
    if (
        not isinstance(raw_publication, dict)
        or set(raw_publication) != _PUBLICATION_FIELDS
        or not isinstance(raw_release_binding, dict)
        or set(raw_release_binding) != _RELEASE_BINDING_FIELDS
        or not isinstance(raw_packages, list)
    ):
        raise RuntimeError("consumer release attestation is incomplete")
    manifest = raw_publication.get("manifest")
    raw_signature = raw_publication.get("signature")
    release_binding = raw_release_binding.get("payload")
    raw_release_signature = raw_release_binding.get("signature")
    if (
        not isinstance(manifest, dict)
        or not isinstance(raw_signature, dict)
        or not isinstance(release_binding, dict)
        or not isinstance(raw_release_signature, dict)
    ):
        raise RuntimeError("consumer release publication evidence is incomplete")
    if set(raw_signature) != _SIGNATURE_FIELDS:
        raise RuntimeError("consumer release signature fields are invalid")
    if set(raw_release_signature) != _RELEASE_SIGNATURE_FIELDS:
        raise RuntimeError("consumer release binding signature fields are invalid")
    try:
        signature = ConsumerReleaseSignature(**raw_signature)
        release_binding_signature = ConsumerReleaseSignature(
            **{
                field: raw_release_signature[field]
                for field in _SIGNATURE_FIELDS
            }
        )
        packages = tuple(ReleaseReceiptPackage(**item) for item in raw_packages)
    except (TypeError, ValueError) as exc:
        raise RuntimeError("consumer release attestation fields are invalid") from exc

    release_version = str(document.get("release_version") or "")
    manifest_bytes = _canonical_json(manifest)
    manifest_digest = hashlib.sha256(manifest_bytes).hexdigest()
    if (
        not release_version
        or manifest.get("release_version") != release_version
        or signature.schema_version != "1"
        or signature.payload != "release-manifest.json"
        or signature.payload_sha256 != manifest_digest
        or signature.algorithm not in _SIGNING_ALGORITHMS
    ):
        raise RuntimeError("consumer release signature does not bind the manifest")
    signature.bytes()

    manifest_assets = _asset_map(manifest)
    package_assets = {package.name: package.assets for package in packages}
    if manifest_assets != package_assets:
        raise RuntimeError("consumer release package assets differ from the signed manifest")
    if len(packages) != 3 or len(package_assets) != 3:
        raise RuntimeError("consumer release attestation must cover three distributions")
    release_binding_bytes = _canonical_json(release_binding)
    release_binding_digest = hashlib.sha256(release_binding_bytes).hexdigest()
    evidence = manifest.get("evidence")
    if not isinstance(evidence, dict):
        raise RuntimeError("signed publication manifest evidence is invalid")
    source_provenance = evidence.get("source_provenance")
    if not isinstance(source_provenance, dict):
        raise RuntimeError("signed publication source provenance is invalid")
    public_key_spki_sha256 = str(
        raw_release_signature.get("public_key_spki_sha256") or ""
    )
    if (
        release_binding.get("schema_version") != "1"
        or release_binding.get("release_version") != release_version
        or release_binding.get("published_at") != document.get("published_at")
        or release_binding.get("manifest_sha256") != manifest_digest
        or release_binding.get("source_repository")
        != source_provenance.get("repository")
        or release_binding.get("source_revision")
        != source_provenance.get("revision")
        or release_binding.get("packages") != [asdict(package) for package in packages]
        or release_binding_signature.schema_version != "1"
        or release_binding_signature.payload != "release-binding.json"
        or release_binding_signature.payload_sha256 != release_binding_digest
        or release_binding_signature.algorithm not in _SIGNING_ALGORITHMS
        or release_binding_signature.algorithm != signature.algorithm
        or _SHA256.fullmatch(public_key_spki_sha256) is None
    ):
        raise RuntimeError(
            "consumer release binding signature does not bind revisions and provenance"
        )
    release_binding_signature.bytes()
    return ConsumerReleaseAttestation(
        schema_version="2",
        release_version=release_version,
        published_at=str(document.get("published_at") or ""),
        packages=packages,
        manifest=manifest,
        manifest_bytes=manifest_bytes,
        signature=signature,
        release_binding=release_binding,
        release_binding_bytes=release_binding_bytes,
        release_binding_signature=release_binding_signature,
        public_key_spki_sha256=public_key_spki_sha256,
    )


def generate_consumer_release_attestation(
    *,
    receipt_path: Path,
    manifest_path: Path,
    signature_path: Path,
    output_path: Path,
    release_binding_signer: ManifestSigner,
    public_key_spki_sha256: str,
) -> Path:
    """Project release evidence into a portable KMS-verifiable attestation."""

    receipt = validate_release_receipt(receipt_path)
    manifest = _json_object(manifest_path, label="signed publication manifest")
    envelope = _json_object(signature_path, label="signed publication envelope")
    manifest_bytes = _canonical_json(manifest)
    if manifest_path.read_bytes() != manifest_bytes:
        raise RuntimeError("signed publication manifest is not canonical JSON")
    if (
        hashlib.sha256(manifest_bytes).hexdigest() != receipt.supply_chain.manifest_sha256
        or hashlib.sha256(signature_path.read_bytes()).hexdigest()
        != receipt.supply_chain.signature_sha256
        or envelope.get("algorithm") != receipt.supply_chain.signature_algorithm
    ):
        raise RuntimeError("release receipt does not match signed publication evidence")

    signature = {field: envelope.get(field) for field in sorted(_SIGNATURE_FIELDS)}
    binding_payload = {
        "schema_version": "1",
        "release_version": receipt.release_version,
        "published_at": receipt.published_at,
        "source_repository": receipt.supply_chain.source_repository,
        "source_revision": receipt.supply_chain.source_revision,
        "manifest_sha256": receipt.supply_chain.manifest_sha256,
        "packages": [asdict(package) for package in receipt.packages],
    }
    binding_bytes = _canonical_json(binding_payload)
    binding_signature = release_binding_signer.sign(binding_bytes)
    if (
        release_binding_signer.algorithm != envelope.get("algorithm")
        or not binding_signature
        or _SHA256.fullmatch(public_key_spki_sha256) is None
    ):
        raise RuntimeError("release binding signer differs from publication trust")
    document = {
        "schema_version": "2",
        "release_version": receipt.release_version,
        "published_at": receipt.published_at,
        "packages": [asdict(package) for package in receipt.packages],
        "publication": {
            "manifest": manifest,
            "signature": signature,
        },
        "release_binding": {
            "payload": binding_payload,
            "signature": {
                "schema_version": "1",
                "algorithm": release_binding_signer.algorithm,
                "payload": "release-binding.json",
                "payload_sha256": hashlib.sha256(binding_bytes).hexdigest(),
                "signature_b64": base64.b64encode(binding_signature).decode("ascii"),
                "public_key_spki_sha256": public_key_spki_sha256,
            },
        },
    }
    attestation = _validate_attestation_document(document)
    content = _pretty_json(attestation.document())
    if output_path.exists() and output_path.read_bytes() != content:
        raise RuntimeError(f"refusing to overwrite different consumer attestation: {output_path}")
    output_path.parent.mkdir(parents=True, exist_ok=True)
    output_path.write_bytes(content)
    return output_path


def validate_consumer_release_attestation(path: Path) -> ConsumerReleaseAttestation:
    """Validate a portable attestation without trusting installed AIGP code."""

    return _validate_attestation_document(_json_object(path, label="consumer release attestation"))


__all__ = [
    "ConsumerReleaseAttestation",
    "ConsumerReleaseSignature",
    "generate_consumer_release_attestation",
    "validate_consumer_release_attestation",
]
