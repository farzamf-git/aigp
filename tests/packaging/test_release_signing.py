"""Focused fail-closed tests for AIGP KMS publication evidence."""

from __future__ import annotations

import hashlib
import json
from pathlib import Path

import pytest

import agentic_harness_testing.publication.__main__ as publication_cli
from agentic_harness_delivery.cd.integrations.aws import (
    AwsKmsManifestSigner,
    AwsKmsManifestVerifier,
)
from agentic_harness_testing.publication.provenance import RepositoryProvenance
from agentic_harness_testing.publication.signing import (
    ReleaseSigningPolicy,
    sign_publication_bundle,
)
from agentic_harness_testing.publication.source_fingerprints import (
    DistributionSourceFingerprint,
)
from agentic_harness_testing.publication.supply_chain import (
    artifact_record,
    generate_publication_bundle,
    verify_publication_bundle,
)

ROOT = Path(__file__).resolve().parents[2]
REGION = "us-west-2"
KEY_ARN = "arn:aws:kms:us-west-2:123456789012:key/00000000-0000-0000-0000-000000000001"


class _Kms:
    def __init__(self) -> None:
        self.verify_calls = 0

    def get_public_key(self, **kwargs):
        assert kwargs == {"KeyId": KEY_ARN}
        return {
            "KeyId": KEY_ARN,
            "KeyUsage": "SIGN_VERIFY",
            "SigningAlgorithms": ["ECDSA_SHA_256"],
            "PublicKey": b"subject-public-key-info",
        }

    def sign(self, **kwargs):
        return {
            "KeyId": KEY_ARN,
            "SigningAlgorithm": kwargs["SigningAlgorithm"],
            "Signature": b"kms-signature:" + kwargs["Message"],
        }

    def verify(self, **kwargs):
        self.verify_calls += 1
        return {
            "KeyId": KEY_ARN,
            "SigningAlgorithm": kwargs["SigningAlgorithm"],
            "SignatureValid": kwargs["Signature"] == b"kms-signature:" + kwargs["Message"],
        }


def _unsigned_bundle(tmp_path: Path) -> tuple[Path, Path]:
    artifact = tmp_path / "aigp_agentic_harness-0.1.0-py3-none-any.whl"
    artifact.write_bytes(b"immutable-wheel")
    publication = tmp_path / "publication"
    generate_publication_bundle(
        publication,
        release_version="0.1.0",
        artifacts=(
            artifact_record(
                artifact,
                distribution="aigp-agentic-harness",
                kind="wheel",
            ),
        ),
        public_api_sha256="a" * 64,
        version_source_sha256="b" * 64,
        source_provenance=RepositoryProvenance(
            repository="agentic-harness",
            revision="d" * 40,
        ),
        source_fingerprints=(
            DistributionSourceFingerprint(
                distribution="aigp-agentic-harness",
                sha256="c" * 64,
            ),
        ),
    )
    return artifact, publication


def test_kms_sign_and_verify_binds_exact_candidate_evidence(tmp_path: Path) -> None:
    artifact, publication = _unsigned_bundle(tmp_path)
    kms = _Kms()
    signer = AwsKmsManifestSigner(
        key_arn=KEY_ARN,
        region_name=REGION,
        client=kms,
    )
    verifier = AwsKmsManifestVerifier(
        trusted_key_arn=KEY_ARN,
        region_name=REGION,
        client=kms,
    )

    signature_path = sign_publication_bundle(publication, signer=signer)
    verified = verify_publication_bundle(
        publication,
        verifier=verifier,
        trusted_key_id=KEY_ARN,
        allowed_algorithms=("ECDSA_SHA_256",),
    )

    assert signature_path.name == "release-manifest.signature.json"
    assert verified.release_version == "0.1.0"
    assert verified.artifacts[0].filename == artifact.name
    assert verified.signing_key_id == KEY_ARN
    assert verified.signing_algorithm == "ECDSA_SHA_256"
    assert kms.verify_calls == 1


def test_verification_rejects_asset_mutation_before_kms(tmp_path: Path) -> None:
    artifact, publication = _unsigned_bundle(tmp_path)
    kms = _Kms()
    sign_publication_bundle(
        publication,
        signer=AwsKmsManifestSigner(
            key_arn=KEY_ARN,
            region_name=REGION,
            client=kms,
        ),
    )
    artifact.write_bytes(b"mutated-wheel")

    with pytest.raises(RuntimeError, match="does not match signed evidence"):
        verify_publication_bundle(
            publication,
            verifier=AwsKmsManifestVerifier(
                trusted_key_arn=KEY_ARN,
                region_name=REGION,
                client=kms,
            ),
            trusted_key_id=KEY_ARN,
            allowed_algorithms=("ECDSA_SHA_256",),
        )
    assert kms.verify_calls == 0


def test_signing_refuses_to_replace_existing_signature(tmp_path: Path) -> None:
    _, publication = _unsigned_bundle(tmp_path)
    signer = AwsKmsManifestSigner(
        key_arn=KEY_ARN,
        region_name=REGION,
        client=_Kms(),
    )
    sign_publication_bundle(publication, signer=signer)

    with pytest.raises(RuntimeError, match="refusing to overwrite"):
        sign_publication_bundle(publication, signer=signer)


def test_candidate_rollover_archives_prior_signed_evidence(tmp_path: Path) -> None:
    candidate_path = tmp_path / "release" / "harness-candidate.json"
    publication = tmp_path / "packaging" / "publication"
    publication.mkdir(parents=True)
    candidate_path.parent.mkdir(parents=True)
    candidate_path.write_text(
        json.dumps({"release_version": "0.1.6"}) + "\n",
        encoding="utf-8",
    )
    for name, content in {
        "release-manifest.json": b'{"release_version":"0.1.6"}\n',
        "release-manifest.signature.json": b"signature",
        "SHA256SUMS": b"hashes",
    }.items():
        (publication / name).write_bytes(content)

    archive = publication_cli._archive_prior_candidate(
        candidate_path,
        publication,
        next_version="0.1.7",
    )

    assert archive == candidate_path.parent / "archive" / "0.1.6"
    assert (archive / "harness-candidate.json").read_bytes() == candidate_path.read_bytes()
    assert (archive / "publication/release-manifest.json").read_bytes() == (
        b'{"release_version":"0.1.6"}\n'
    )
    assert (archive / "publication/release-manifest.signature.json").read_bytes() == b"signature"
    assert not (publication / "release-manifest.signature.json").exists()


def test_candidate_rollover_refuses_to_replace_different_archive(tmp_path: Path) -> None:
    candidate_path = tmp_path / "release" / "harness-candidate.json"
    publication = tmp_path / "packaging" / "publication"
    publication.mkdir(parents=True)
    candidate_path.parent.mkdir(parents=True)
    candidate_path.write_text(
        json.dumps({"release_version": "0.1.6"}) + "\n",
        encoding="utf-8",
    )
    (publication / "release-manifest.signature.json").write_bytes(b"signature")
    archive_candidate = candidate_path.parent / "archive/0.1.6/harness-candidate.json"
    archive_candidate.parent.mkdir(parents=True)
    archive_candidate.write_bytes(b"different")

    with pytest.raises(RuntimeError, match="different evidence"):
        publication_cli._archive_prior_candidate(
            candidate_path,
            publication,
            next_version="0.1.7",
        )

    assert (publication / "release-manifest.signature.json").is_file()


def test_candidate_rollover_reuses_complete_archive_when_mutable_signature_was_pruned(
    tmp_path: Path,
) -> None:
    candidate_path = tmp_path / "release" / "harness-candidate.json"
    publication = tmp_path / "packaging" / "publication"
    candidate_path.parent.mkdir(parents=True)
    publication.mkdir(parents=True)
    signature = b"archived-signature"
    candidate = {
        "release_version": "0.1.6",
        "supply_chain": {"signature_sha256": hashlib.sha256(signature).hexdigest()},
    }
    candidate_path.write_text(json.dumps(candidate) + "\n", encoding="utf-8")
    archive = candidate_path.parent / "archive/0.1.6"
    (archive / "publication").mkdir(parents=True)
    (archive / "harness-candidate.json").write_bytes(candidate_path.read_bytes())
    (archive / "publication/release-manifest.signature.json").write_bytes(signature)

    resolved = publication_cli._archive_prior_candidate(
        candidate_path,
        publication,
        next_version="0.1.7",
    )

    assert resolved == archive
    assert not (publication / "release-manifest.signature.json").exists()


def test_candidate_rollover_rejects_archive_with_wrong_signature_digest(
    tmp_path: Path,
) -> None:
    candidate_path = tmp_path / "release" / "harness-candidate.json"
    publication = tmp_path / "packaging" / "publication"
    candidate_path.parent.mkdir(parents=True)
    publication.mkdir(parents=True)
    candidate = {
        "release_version": "0.1.6",
        "supply_chain": {"signature_sha256": hashlib.sha256(b"expected").hexdigest()},
    }
    candidate_path.write_text(json.dumps(candidate) + "\n", encoding="utf-8")
    archive = candidate_path.parent / "archive/0.1.6"
    (archive / "publication").mkdir(parents=True)
    (archive / "harness-candidate.json").write_bytes(candidate_path.read_bytes())
    (archive / "publication/release-manifest.signature.json").write_bytes(b"different")

    with pytest.raises(RuntimeError, match="without its detached signature"):
        publication_cli._archive_prior_candidate(
            candidate_path,
            publication,
            next_version="0.1.7",
        )


def test_candidate_rollover_does_not_trust_archive_without_recorded_signature_digest(
    tmp_path: Path,
) -> None:
    candidate_path = tmp_path / "release" / "harness-candidate.json"
    publication = tmp_path / "packaging" / "publication"
    candidate_path.parent.mkdir(parents=True)
    publication.mkdir(parents=True)
    candidate_path.write_text(
        json.dumps({"release_version": "0.1.6"}) + "\n",
        encoding="utf-8",
    )
    archive = candidate_path.parent / "archive/0.1.6"
    (archive / "publication").mkdir(parents=True)
    (archive / "harness-candidate.json").write_bytes(candidate_path.read_bytes())
    (archive / "publication/release-manifest.signature.json").write_bytes(b"unbound")

    with pytest.raises(RuntimeError, match="without its detached signature"):
        publication_cli._archive_prior_candidate(
            candidate_path,
            publication,
            next_version="0.1.7",
        )


def test_candidate_rollover_recovers_after_unsigned_bundle_was_regenerated(
    tmp_path: Path,
) -> None:
    candidate_path = tmp_path / "release" / "harness-candidate.json"
    publication = tmp_path / "packaging" / "publication"
    publication.mkdir(parents=True)
    candidate_path.parent.mkdir(parents=True)
    candidate_path.write_text(
        json.dumps({"release_version": "0.1.6"}) + "\n",
        encoding="utf-8",
    )
    (publication / "release-manifest.json").write_text(
        json.dumps({"release_version": "0.1.7"}) + "\n",
        encoding="utf-8",
    )
    (publication / "release-manifest.signature.json").write_bytes(b"old-signature")

    archive = publication_cli._archive_prior_candidate(
        candidate_path,
        publication,
        next_version="0.1.7",
    )

    assert archive is not None
    assert (archive / "release-manifest.signature.json").read_bytes() == b"old-signature"
    assert not (archive / "publication/release-manifest.json").exists()
    assert not (publication / "release-manifest.signature.json").exists()


def test_verification_rejects_untrusted_envelope_key(tmp_path: Path) -> None:
    _, publication = _unsigned_bundle(tmp_path)
    kms = _Kms()
    sign_publication_bundle(
        publication,
        signer=AwsKmsManifestSigner(
            key_arn=KEY_ARN,
            region_name=REGION,
            client=kms,
        ),
    )
    signature_path = publication / "release-manifest.signature.json"
    envelope = json.loads(signature_path.read_text(encoding="utf-8"))
    envelope["key_id"] = KEY_ARN[:-1] + "2"
    signature_path.write_text(
        json.dumps(envelope, sort_keys=True, separators=(",", ":")) + "\n",
        encoding="utf-8",
    )

    with pytest.raises(RuntimeError, match="trusted signing policy"):
        verify_publication_bundle(
            publication,
            verifier=AwsKmsManifestVerifier(
                trusted_key_arn=KEY_ARN,
                region_name=REGION,
                client=kms,
            ),
            trusted_key_id=KEY_ARN,
            allowed_algorithms=("ECDSA_SHA_256",),
        )
    assert kms.verify_calls == 0


def test_committed_signing_policy_requires_operator_environment(monkeypatch) -> None:
    policy = ReleaseSigningPolicy.load(ROOT)
    monkeypatch.delenv(policy.key_arn_environment, raising=False)
    monkeypatch.delenv(policy.region_environment, raising=False)

    assert policy.required is True
    assert policy.provider == "aws-kms"
    with pytest.raises(RuntimeError, match=policy.key_arn_environment):
        policy.resolve_key_arn()
    with pytest.raises(RuntimeError, match=policy.region_environment):
        policy.resolve_region()


def test_candidate_cli_fails_before_build_when_signing_identity_is_missing(
    monkeypatch,
) -> None:
    policy = ReleaseSigningPolicy.load(ROOT)
    monkeypatch.delenv(policy.key_arn_environment, raising=False)
    monkeypatch.delenv(policy.region_environment, raising=False)
    monkeypatch.setattr(
        publication_cli,
        "certify_distributions",
        lambda *_args, **_kwargs: (_ for _ in ()).throw(
            AssertionError("candidate build must not start without signing identity")
        ),
    )

    with pytest.raises(RuntimeError, match=policy.key_arn_environment):
        publication_cli.main(["candidate", "--repository-root", str(ROOT)])
