"""Consumer attestations retain signed assets without embedding AWS identities."""

from __future__ import annotations

import base64
import hashlib
import json
from pathlib import Path

import pytest

from agentic_harness_testing.publication.attestations import (
    generate_consumer_release_attestation,
    validate_consumer_release_attestation,
)

PACKAGES = (
    "aigp-agentic-harness",
    "aigp-agentic-harness-delivery",
    "aigp-agentic-harness-testing",
)
PUBLIC_KEY = b"subject-public-key-info"


class _Signer:
    algorithm = "ECDSA_SHA_256"
    key_id = "test-key"

    def sign(self, payload: bytes) -> bytes:
        return hashlib.sha256(b"release-binding:" + payload).digest()


def _canonical(value: object) -> bytes:
    return (json.dumps(value, sort_keys=True, separators=(",", ":")) + "\n").encode()


def _evidence(tmp_path: Path) -> tuple[Path, Path, Path]:
    artifacts = []
    packages = []
    for index, name in enumerate(PACKAGES, start=1):
        wheel = f"{name.replace('-', '_')}-1.2.3-py3-none-any.whl"
        sdist = f"{name.replace('-', '_')}-1.2.3.tar.gz"
        assets = {wheel: str(index) * 64, sdist: str(index + 3) * 64}
        packages.append(
            {
                "name": name,
                "release_revision": f"cmV2aXNpb24{index}",
                "source_sha256": "a" * 64,
                "assets": assets,
            }
        )
        artifacts.extend(
            {
                "distribution": name,
                "filename": filename,
                "kind": "wheel" if filename.endswith(".whl") else "sdist",
                "sha256": digest,
                "size": 10,
            }
            for filename, digest in assets.items()
        )
    manifest = {
        "schema_version": "3",
        "release_version": "1.2.3",
        "artifacts": artifacts,
        "evidence": {
            "hashes_sha256": "b" * 64,
            "public_api_sha256": "c" * 64,
            "sbom_sha256": "d" * 64,
            "version_source_sha256": "e" * 64,
            "source_provenance": {
                "repository": "agentic-harness",
                "revision": "f" * 40,
                "clean": True,
            },
            "source_fingerprints": [
                {"distribution": name, "sha256": "a" * 64} for name in PACKAGES
            ],
        },
    }
    manifest_path = tmp_path / "release-manifest.json"
    manifest_path.write_bytes(_canonical(manifest))
    signature = {
        "schema_version": "1",
        "algorithm": "ECDSA_SHA_256",
        "key_id": ("arn:aws:kms:us-west-2:123456789012:key/00000000-0000-0000-0000-000000000001"),
        "payload": manifest_path.name,
        "payload_sha256": hashlib.sha256(manifest_path.read_bytes()).hexdigest(),
        "signature_b64": base64.b64encode(b"signature").decode(),
    }
    signature_path = tmp_path / "release-manifest.signature.json"
    signature_path.write_bytes(_canonical(signature))
    receipt = {
        "schema_version": "3",
        "release_version": "1.2.3",
        "published_at": "2026-09-30T00:00:00+00:00",
        "packages": packages,
        "supply_chain": {
            "manifest_sha256": hashlib.sha256(manifest_path.read_bytes()).hexdigest(),
            "hashes_sha256": "b" * 64,
            "sbom_sha256": "d" * 64,
            "signature_sha256": hashlib.sha256(signature_path.read_bytes()).hexdigest(),
            "signature_algorithm": "ECDSA_SHA_256",
            "source_binding": "signed-manifest",
            "source_repository": "agentic-harness",
            "source_revision": "f" * 40,
        },
    }
    receipt_path = tmp_path / "receipt.json"
    receipt_path.write_text(json.dumps(receipt), encoding="utf-8")
    return receipt_path, manifest_path, signature_path


def test_consumer_attestation_omits_provider_identity_but_retains_signature(
    tmp_path: Path,
) -> None:
    receipt, manifest, signature = _evidence(tmp_path)
    output = tmp_path / "attestation.json"

    generate_consumer_release_attestation(
        receipt_path=receipt,
        manifest_path=manifest,
        signature_path=signature,
        output_path=output,
        release_binding_signer=_Signer(),
        public_key_spki_sha256=hashlib.sha256(PUBLIC_KEY).hexdigest(),
    )

    attestation = validate_consumer_release_attestation(output)
    serialized = output.read_text(encoding="utf-8")
    assert attestation.release_version == "1.2.3"
    assert attestation.signature.bytes() == b"signature"
    assert attestation.release_binding_signature.bytes()
    assert attestation.release_binding["source_revision"] == "f" * 40
    assert "123456789012" not in serialized
    assert "key_id" not in serialized


def test_consumer_attestation_rejects_unsigned_asset_drift(tmp_path: Path) -> None:
    receipt, manifest, signature = _evidence(tmp_path)
    output = tmp_path / "attestation.json"
    generate_consumer_release_attestation(
        receipt_path=receipt,
        manifest_path=manifest,
        signature_path=signature,
        output_path=output,
        release_binding_signer=_Signer(),
        public_key_spki_sha256=hashlib.sha256(PUBLIC_KEY).hexdigest(),
    )
    document = json.loads(output.read_text(encoding="utf-8"))
    document["packages"][0]["assets"][next(iter(document["packages"][0]["assets"]))] = "f" * 64
    output.write_text(json.dumps(document), encoding="utf-8")

    with pytest.raises(RuntimeError, match="differ from the signed manifest"):
        validate_consumer_release_attestation(output)


def test_consumer_attestation_rejects_signature_binding_drift(tmp_path: Path) -> None:
    receipt, manifest, signature = _evidence(tmp_path)
    output = tmp_path / "attestation.json"
    generate_consumer_release_attestation(
        receipt_path=receipt,
        manifest_path=manifest,
        signature_path=signature,
        output_path=output,
        release_binding_signer=_Signer(),
        public_key_spki_sha256=hashlib.sha256(PUBLIC_KEY).hexdigest(),
    )
    document = json.loads(output.read_text(encoding="utf-8"))
    document["publication"]["signature"]["payload_sha256"] = "f" * 64
    output.write_text(json.dumps(document), encoding="utf-8")

    with pytest.raises(RuntimeError, match="does not bind"):
        validate_consumer_release_attestation(output)


def test_consumer_attestation_rejects_unsigned_release_revision_drift(
    tmp_path: Path,
) -> None:
    receipt, manifest, signature = _evidence(tmp_path)
    output = tmp_path / "attestation.json"
    generate_consumer_release_attestation(
        receipt_path=receipt,
        manifest_path=manifest,
        signature_path=signature,
        output_path=output,
        release_binding_signer=_Signer(),
        public_key_spki_sha256=hashlib.sha256(PUBLIC_KEY).hexdigest(),
    )
    document = json.loads(output.read_text(encoding="utf-8"))
    document["packages"][0]["release_revision"] = "Zm9yZ2VkLXJldmlzaW9u"
    output.write_text(json.dumps(document), encoding="utf-8")

    with pytest.raises(RuntimeError, match="does not bind revisions"):
        validate_consumer_release_attestation(output)
