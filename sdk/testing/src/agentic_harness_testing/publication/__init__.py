"""Publication-hardening interfaces for coordinated AIGP releases."""

from agentic_harness_testing.publication.attestations import (
    ConsumerReleaseAttestation,
    ConsumerReleaseSignature,
    generate_consumer_release_attestation,
    validate_consumer_release_attestation,
)
from agentic_harness_testing.publication.compatibility import (
    ApiCompatibility,
    build_public_api_snapshot,
    check_public_api_snapshot,
    write_public_api_snapshot,
)
from agentic_harness_testing.publication.provenance import (
    RepositoryProvenance,
    resolve_repository_provenance,
)
from agentic_harness_testing.publication.receipts import (
    ReleaseReceipt,
    ReleaseReceiptPackage,
    ReleaseReceiptSupplyChain,
    check_release_source_immutability,
    generate_release_receipt,
    validate_release_receipt,
)
from agentic_harness_testing.publication.signing import (
    AwsKmsManifestSigner,
    AwsKmsManifestVerifier,
    ReleaseSigningPolicy,
    sign_publication_bundle,
    sign_publication_bundle_with_kms,
    verify_publication_bundle_with_kms,
)
from agentic_harness_testing.publication.source_fingerprints import (
    DistributionSourceFingerprint,
    distribution_source_fingerprints,
)
from agentic_harness_testing.publication.supply_chain import (
    ArtifactRecord,
    ManifestSignatureVerifier,
    ManifestSigner,
    PublicationBundle,
    ValidatedPublicationBundle,
    VerifiedPublicationBundle,
    generate_publication_bundle,
    validate_publication_bundle,
    verify_publication_bundle,
)
from agentic_harness_testing.publication.versioning import (
    ReleaseVersion,
    check_rendered_release_metadata,
    load_release_version,
    render_release_metadata,
)

__all__ = [
    "ApiCompatibility",
    "ArtifactRecord",
    "ConsumerReleaseAttestation",
    "ConsumerReleaseSignature",
    "DistributionSourceFingerprint",
    "AwsKmsManifestSigner",
    "AwsKmsManifestVerifier",
    "ManifestSignatureVerifier",
    "ManifestSigner",
    "PublicationBundle",
    "ReleaseSigningPolicy",
    "ReleaseReceipt",
    "ReleaseReceiptPackage",
    "ReleaseReceiptSupplyChain",
    "RepositoryProvenance",
    "ReleaseVersion",
    "ValidatedPublicationBundle",
    "VerifiedPublicationBundle",
    "build_public_api_snapshot",
    "check_public_api_snapshot",
    "check_rendered_release_metadata",
    "check_release_source_immutability",
    "generate_publication_bundle",
    "generate_consumer_release_attestation",
    "generate_release_receipt",
    "distribution_source_fingerprints",
    "load_release_version",
    "render_release_metadata",
    "resolve_repository_provenance",
    "sign_publication_bundle",
    "sign_publication_bundle_with_kms",
    "validate_publication_bundle",
    "validate_consumer_release_attestation",
    "verify_publication_bundle",
    "verify_publication_bundle_with_kms",
    "validate_release_receipt",
    "write_public_api_snapshot",
]
