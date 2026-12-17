"""Publication metadata checks and signed AIGP candidate generation."""

from __future__ import annotations

import argparse
import hashlib
import json
import shutil
from pathlib import Path

from agentic_harness_delivery.cd.codeartifact import (
    PackagePublicationPolicy,
    create_candidate_manifest,
)
from agentic_harness_delivery.cd.integrations.aws import (
    AwsKmsManifestSigner,
    AwsKmsManifestVerifier,
)
from agentic_harness_testing.packaging import certify_distributions
from agentic_harness_testing.publication.attestations import (
    generate_consumer_release_attestation,
)
from agentic_harness_testing.publication.compatibility import (
    check_public_api_snapshot,
    write_public_api_snapshot,
)
from agentic_harness_testing.publication.receipts import (
    check_release_source_immutability,
    generate_release_receipt,
)
from agentic_harness_testing.publication.signing import (
    ReleaseSigningPolicy,
    sign_publication_bundle_with_kms,
    verify_publication_bundle_with_kms,
)
from agentic_harness_testing.publication.versioning import (
    check_rendered_release_metadata,
    load_release_version,
    render_release_metadata,
)


def _archive_prior_candidate(
    candidate_path: Path,
    publication_directory: Path,
    *,
    next_version: str,
) -> Path | None:
    """Archive a prior signed candidate before reusing its evidence directory."""

    if not candidate_path.is_file():
        return None
    candidate = json.loads(candidate_path.read_text(encoding="utf-8"))
    prior_version = str(candidate.get("release_version") or "")
    if not prior_version or prior_version == next_version:
        return None

    archive = candidate_path.parent / "archive" / prior_version
    publication_archive = archive / "publication"
    archived_candidate = archive / candidate_path.name
    archived_signatures = (
        publication_archive / "release-manifest.signature.json",
        archive / "release-manifest.signature.json",
    )
    if archived_candidate.is_file():
        if archived_candidate.read_bytes() != candidate_path.read_bytes():
            raise RuntimeError(
                f"release archive already contains different evidence for {prior_version}"
            )
        expected_signature = str(
            (candidate.get("supply_chain") or {}).get("signature_sha256") or ""
        )
        for archived_signature in archived_signatures:
            if (
                expected_signature
                and archived_signature.is_file()
                and hashlib.sha256(archived_signature.read_bytes()).hexdigest()
                == expected_signature
            ):
                # The immutable archive is already complete. Mutable build
                # evidence may have been pruned by a later packaging test.
                (publication_directory / "release-manifest.signature.json").unlink(
                    missing_ok=True
                )
                return archive

    signature = publication_directory / "release-manifest.signature.json"
    if not signature.is_file():
        raise RuntimeError("prior candidate exists without its detached signature")

    publication_archive.mkdir(parents=True, exist_ok=True)

    sources = ((candidate_path, archive / candidate_path.name),)
    manifest = publication_directory / "release-manifest.json"
    manifest_version = ""
    if manifest.is_file():
        manifest_version = str(
            json.loads(manifest.read_text(encoding="utf-8")).get("release_version") or ""
        )
    if manifest_version == prior_version:
        sources += tuple(
            (source, publication_archive / source.name)
            for source in sorted(publication_directory.iterdir())
            if source.is_file()
        )
    else:
        # Recover an interrupted rollover without mislabelling a newly
        # generated unsigned bundle as evidence for the prior release.
        sources += ((signature, archive / signature.name),)
    for source, destination in sources:
        if destination.exists():
            if destination.read_bytes() != source.read_bytes():
                raise RuntimeError(
                    f"release archive already contains different evidence for {prior_version}"
                )
            continue
        shutil.copy2(source, destination)

    signature.unlink()
    return archive


def _build_candidate(arguments: argparse.Namespace, root: Path) -> Path:
    package_policy = PackagePublicationPolicy.load(root)
    signing_policy = ReleaseSigningPolicy.load(root)
    key_arn = signing_policy.resolve_key_arn()
    region = signing_policy.resolve_region()
    output = (
        arguments.artifacts.resolve()
        if arguments.artifacts is not None
        else signing_policy.publication_directory.parent.resolve()
    )
    if output != signing_policy.publication_directory.parent.resolve():
        raise RuntimeError(
            "candidate artifacts output must own the policy publication evidence directory"
        )
    release_version = load_release_version(root).value
    candidate_path = arguments.candidate or package_policy.candidate_manifest_path
    _archive_prior_candidate(
        candidate_path,
        signing_policy.publication_directory,
        next_version=release_version,
    )
    proof = certify_distributions(root, output)
    if not proof.passed or proof.release_version != release_version:
        raise RuntimeError("artifact-only AIGP certification did not pass")

    signature_path = signing_policy.publication_directory / "release-manifest.signature.json"
    if signature_path.exists():
        verify_publication_bundle_with_kms(root)
    else:
        sign_publication_bundle_with_kms(root)
        verify_publication_bundle_with_kms(root)

    verifier = AwsKmsManifestVerifier(
        trusted_key_arn=key_arn,
        region_name=region,
        allowed_algorithms=signing_policy.allowed_algorithms,
    )
    candidate = create_candidate_manifest(
        output,
        packages=package_policy.packages,
        release_version=release_version,
        publication_directory=signing_policy.publication_directory,
        verifier=verifier,
        trusted_key_id=key_arn,
        allowed_signing_algorithms=signing_policy.allowed_algorithms,
    )
    return candidate.write(candidate_path)


def main(argv: list[str] | None = None) -> int:
    """Check or intentionally update generated publication metadata."""

    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "control",
        choices=("versions", "api", "candidate", "receipts", "attestation"),
    )
    parser.add_argument("--repository-root", type=Path, default=Path.cwd())
    parser.add_argument("--artifacts", type=Path)
    parser.add_argument("--candidate", type=Path)
    parser.add_argument("--verification-evidence", type=Path)
    parser.add_argument("--receipt", type=Path)
    parser.add_argument("--manifest", type=Path)
    parser.add_argument("--signature", type=Path)
    parser.add_argument("--output", type=Path)
    mode = parser.add_mutually_exclusive_group()
    mode.add_argument("--check", action="store_true")
    mode.add_argument("--write", action="store_true")
    arguments = parser.parse_args(argv)

    root = arguments.repository_root.resolve()
    if arguments.control in {"versions", "api", "receipts", "attestation"} and (
        arguments.check == arguments.write
    ):
        parser.error(
            "versions, api, receipts, and attestation require exactly one of --check or --write"
        )
    if arguments.control == "candidate" and (arguments.check or arguments.write):
        parser.error("candidate generation does not accept --check or --write")
    if arguments.control == "versions":
        if arguments.check:
            check_rendered_release_metadata(root)
        else:
            for path in render_release_metadata(root):
                print(path.relative_to(root))
    elif arguments.control == "api" and arguments.check:
        check_public_api_snapshot(root)
    elif arguments.control == "api":
        print(write_public_api_snapshot(root).relative_to(root))
    elif arguments.control == "receipts" and arguments.check:
        check_release_source_immutability(root)
    elif arguments.control == "receipts":
        if arguments.verification_evidence is None:
            parser.error("receipts --write requires --verification-evidence")
        package_policy = PackagePublicationPolicy.load(root)
        receipt_path = generate_release_receipt(
            root,
            candidate_path=arguments.candidate or package_policy.candidate_manifest_path,
            verification_evidence_path=arguments.verification_evidence,
            output_path=arguments.output,
        )
        print(receipt_path.relative_to(root) if receipt_path.is_relative_to(root) else receipt_path)
    elif arguments.control == "attestation":
        if arguments.check:
            from agentic_harness_testing.publication.attestations import (
                validate_consumer_release_attestation,
            )

            attestation_path = arguments.output or (
                root
                / "blueprints"
                / "release"
                / "attestations"
                / f"{load_release_version(root).value}.json"
            )
            validate_consumer_release_attestation(attestation_path)
            print(
                attestation_path.relative_to(root)
                if attestation_path.is_relative_to(root)
                else attestation_path
            )
        else:
            if not all((arguments.receipt, arguments.manifest, arguments.signature)):
                parser.error(
                    "attestation --write requires --receipt, --manifest, and --signature"
                )
            signing_policy = ReleaseSigningPolicy.load(root)
            signer = AwsKmsManifestSigner(
                key_arn=signing_policy.resolve_key_arn(),
                region_name=signing_policy.resolve_region(),
                algorithm=signing_policy.allowed_algorithms[0],
            )
            attestation_path = generate_consumer_release_attestation(
                receipt_path=arguments.receipt,
                manifest_path=arguments.manifest,
                signature_path=arguments.signature,
                output_path=arguments.output
                or (
                    root
                    / "blueprints"
                    / "release"
                    / "attestations"
                    / f"{load_release_version(root).value}.json"
                ),
                release_binding_signer=signer,
                public_key_spki_sha256=signer.public_key_spki_sha256,
            )
            print(
                attestation_path.relative_to(root)
                if attestation_path.is_relative_to(root)
                else attestation_path
            )
    else:
        print(_build_candidate(arguments, root))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
