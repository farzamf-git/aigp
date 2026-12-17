"""Fail-closed signing workflow for AIGP publication evidence."""

from __future__ import annotations

import base64
import json
import os
import tomllib
from dataclasses import dataclass
from pathlib import Path

from agentic_harness_delivery.cd.integrations.aws.kms_signing import (
    AwsKmsManifestSigner,
    AwsKmsManifestVerifier,
    ManifestSignatureVerifier,
    ManifestSigner,
)
from agentic_harness_testing.publication.supply_chain import (
    VerifiedPublicationBundle,
    validate_publication_bundle,
    verify_publication_bundle,
)


def _canonical_json(value: object) -> bytes:
    return (json.dumps(value, sort_keys=True, separators=(",", ":")) + "\n").encode()


@dataclass(frozen=True, slots=True)
class ReleaseSigningPolicy:
    """Committed signer trust and evidence-location policy."""

    required: bool
    provider: str
    key_arn_environment: str
    region_environment: str
    allowed_algorithms: tuple[str, ...]
    publication_directory: Path

    @classmethod
    def load(cls, repository_root: Path) -> ReleaseSigningPolicy:
        path = repository_root / "blueprints/release/codeartifact-publication.toml"
        raw = tomllib.loads(path.read_text(encoding="utf-8"))
        policy = cls(
            required=bool(raw.get("signature_required")),
            provider=str(raw.get("signing_provider") or ""),
            key_arn_environment=str(raw.get("signing_key_arn_environment") or ""),
            region_environment=str(raw.get("signing_region_environment") or ""),
            allowed_algorithms=tuple(
                str(item) for item in raw.get("allowed_signing_algorithms", ())
            ),
            publication_directory=repository_root
            / str(raw.get("publication_evidence_directory") or ""),
        )
        if policy.provider != "aws-kms":
            raise RuntimeError("AIGP publication requires the aws-kms signing provider")
        if (
            not policy.key_arn_environment
            or not policy.region_environment
            or not policy.allowed_algorithms
        ):
            raise RuntimeError("AIGP KMS signing policy is incomplete")
        return policy

    def resolve_key_arn(self) -> str:
        key_arn = os.environ.get(self.key_arn_environment, "").strip()
        if not key_arn:
            raise RuntimeError(
                f"release signing key ARN is missing from {self.key_arn_environment}"
            )
        return key_arn

    def resolve_region(self) -> str:
        region = os.environ.get(self.region_environment, "").strip()
        if not region:
            raise RuntimeError(f"release signing Region is missing from {self.region_environment}")
        return region


def sign_publication_bundle(
    publication_directory: Path,
    *,
    signer: ManifestSigner,
) -> Path:
    """Sign a validated publication bundle without replacing existing evidence."""

    validated = validate_publication_bundle(publication_directory)
    signature_path = publication_directory / "release-manifest.signature.json"
    if signature_path.exists():
        raise RuntimeError("release signature already exists; refusing to overwrite evidence")
    if signer.algorithm not in {"ECDSA_SHA_256", "RSASSA_PSS_SHA_256"} or not signer.key_id:
        raise RuntimeError("release signer violates the accepted signing policy")
    signature = signer.sign(validated.manifest_bytes)
    if not signature:
        raise RuntimeError("release signer returned an empty signature")
    envelope = {
        "schema_version": "1",
        "algorithm": signer.algorithm,
        "key_id": signer.key_id,
        "payload": "release-manifest.json",
        "payload_sha256": validated.manifest_sha256,
        "signature_b64": base64.b64encode(signature).decode("ascii"),
    }
    signature_path.write_bytes(_canonical_json(envelope))
    return signature_path


def sign_publication_bundle_with_kms(
    repository_root: Path,
    *,
    client=None,
) -> Path:
    """Resolve committed policy and sign with its operator-supplied KMS key."""

    policy = ReleaseSigningPolicy.load(repository_root)
    signer = AwsKmsManifestSigner(
        key_arn=policy.resolve_key_arn(),
        region_name=policy.resolve_region(),
        algorithm=policy.allowed_algorithms[0],
        client=client,
    )
    return sign_publication_bundle(policy.publication_directory, signer=signer)


def verify_publication_bundle_with_kms(
    repository_root: Path,
    *,
    client=None,
) -> VerifiedPublicationBundle:
    """Verify committed release evidence against the operator-trusted KMS key."""

    policy = ReleaseSigningPolicy.load(repository_root)
    key_arn = policy.resolve_key_arn()
    verifier = AwsKmsManifestVerifier(
        trusted_key_arn=key_arn,
        region_name=policy.resolve_region(),
        allowed_algorithms=policy.allowed_algorithms,
        client=client,
    )
    return verify_publication_bundle(
        policy.publication_directory,
        verifier=verifier,
        trusted_key_id=key_arn,
        allowed_algorithms=policy.allowed_algorithms,
    )


__all__ = [
    "AwsKmsManifestSigner",
    "AwsKmsManifestVerifier",
    "ManifestSignatureVerifier",
    "ManifestSigner",
    "ReleaseSigningPolicy",
    "sign_publication_bundle",
    "sign_publication_bundle_with_kms",
    "verify_publication_bundle_with_kms",
]
