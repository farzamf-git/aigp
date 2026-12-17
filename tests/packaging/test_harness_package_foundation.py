"""Package-foundation checks for the independent AIGP product."""

from __future__ import annotations

import hashlib
import json
import tomllib
from pathlib import Path

import agentic_harness.shared.config
import agentic_harness.shared.contracts
from agentic_harness.shared import config, contracts
from agentic_harness_testing.packaging import certify_distributions
from agentic_harness_testing.publication import (
    DistributionSourceFingerprint,
    RepositoryProvenance,
    build_public_api_snapshot,
    check_public_api_snapshot,
    check_rendered_release_metadata,
    generate_publication_bundle,
    load_release_version,
    validate_release_receipt,
)
from agentic_harness_testing.publication.supply_chain import artifact_record

ROOT = Path(__file__).resolve().parents[2]
TOPOLOGY = ROOT / "blueprints" / "release" / "package-topology.toml"
PUBLICATION = ROOT / "blueprints" / "release" / "codeartifact-publication.toml"


def test_target_foundation_paths_preserve_public_object_identity() -> None:
    """The migration facade must not create duplicate model class identities."""
    assert contracts.ImmutableSchema is agentic_harness.shared.contracts.ImmutableSchema
    assert contracts.InterfaceContract is agentic_harness.shared.contracts.InterfaceContract
    assert config.ConfigModel is agentic_harness.shared.config.ConfigModel
    assert config.InfrastructureReferenceManifest is (
        agentic_harness.shared.config.InfrastructureReferenceManifest
    )


def test_first_slice_packages_publish_pep561_markers() -> None:
    markers = (
        ROOT / "sdk/runtime/src/agentic_harness/py.typed",
        ROOT / "sdk/delivery/src/agentic_harness_delivery/py.typed",
        ROOT / "sdk/testing/src/agentic_harness_testing/py.typed",
    )
    assert all(marker.is_file() for marker in markers)


def test_release_topology_is_explicit_and_publication_gates_agree() -> None:
    topology = tomllib.loads(TOPOLOGY.read_text(encoding="utf-8"))
    publication = tomllib.loads(PUBLICATION.read_text(encoding="utf-8"))

    assert topology["schema_version"] == "1"
    assert topology["version_source"] == "blueprints/release/version.toml"
    assert topology["public_api_snapshot"] == "blueprints/release/public-api-v1.json"
    assert topology["distribution_prefix"] == "aigp"
    assert isinstance(topology["publication_enabled"], bool)
    assert topology["publication_enabled"] is publication["publication_enabled"]
    assert topology["organization"] == {
        "display_name": "AIGP Foundations",
        "python_identifier": "aigp_foundations",
        "github_owner": "example-org",
        "distribution_prefix": topology["distribution_prefix"],
    }
    release = load_release_version(ROOT)
    assert release.source == ROOT / topology["version_source"]
    assert {
        tomllib.loads((ROOT / f"sdk/{name}/pyproject.toml").read_text())["project"]["version"]
        for name in ("runtime", "delivery", "testing")
    } == {release.value}
    check_rendered_release_metadata(ROOT)

    distributions = topology["distributions"]
    assert set(distributions) == {"runtime", "delivery", "testing"}
    assert {item["import_name"] for item in distributions.values()} == {
        "agentic_harness",
        "agentic_harness_delivery",
        "agentic_harness_testing",
    }
    assert all(item["source_inputs"] for item in distributions.values())
    assert topology["supply_chain"] == {
        "artifacts_per_distribution": ["wheel", "sdist"],
        "signature_required": True,
        "signing_provider": "aws-kms",
        "candidate_binding": "exact-assets",
        "promotion_mode": "copy-exact-codeartifact-revision",
    }


def test_workspace_lock_matches_canonical_release_version() -> None:
    lock = tomllib.loads((ROOT / "uv.lock").read_text(encoding="utf-8"))
    release_version = load_release_version(ROOT).value
    expected_sources = {
        "aigp-agentic-harness": "sdk/runtime",
        "aigp-agentic-harness-delivery": "sdk/delivery",
        "aigp-agentic-harness-testing": "sdk/testing",
    }
    records = {
        record["name"]: record
        for record in lock["package"]
        if record.get("name") in expected_sources
    }

    assert set(records) == set(expected_sources)
    assert {record["version"] for record in records.values()} == {release_version}
    assert {
        name: record["source"]["editable"] for name, record in records.items()
    } == expected_sources


def test_latest_release_receipt_is_non_secret_and_complete() -> None:
    receipts = tuple(sorted((ROOT / "blueprints/release/releases").glob("*.json")))
    assert receipts
    receipt_path = receipts[-1]
    release_version = receipt_path.stem
    receipt = json.loads(
        receipt_path.read_text(encoding="utf-8")
    )

    assert receipt["schema_version"] == "3"
    assert receipt["release_version"] == release_version
    assert receipt["supply_chain"]["source_repository"] == "agentic-harness"
    assert len(receipt["supply_chain"]["source_revision"]) == 40
    assert {package["name"] for package in receipt["packages"]} == {
        "aigp-agentic-harness",
        "aigp-agentic-harness-delivery",
        "aigp-agentic-harness-testing",
    }
    assert all(package["release_revision"] for package in receipt["packages"])
    assert all(len(package["source_sha256"]) == 64 for package in receipt["packages"])
    assert all(
        len(digest) == 64
        for package in receipt["packages"]
        for digest in package["assets"].values()
    )
    serialized = json.dumps(receipt, sort_keys=True).lower()
    assert "account_id" not in serialized
    assert "repository_endpoint" not in serialized
    assert "role_arn" not in serialized
    assert "signing_key_arn" not in serialized
    validate_release_receipt(receipt_path)


def test_canonical_public_api_is_recorded() -> None:
    topology = tomllib.loads(TOPOLOGY.read_text(encoding="utf-8"))
    canonical_api = topology["canonical_api"]

    assert topology["repository"] == {
        "name": "agentic-harness",
        "canonical_slug": "farzamf-git/aigp",
    }
    assert canonical_api["canonical_import_prefixes"] == [
        "agentic_harness",
        "agentic_harness_delivery",
        "agentic_harness_testing",
    ]
    assert canonical_api["compatibility_aliases_allowed"] is False


def test_workspace_contains_only_three_harness_distributions() -> None:
    projects = {
        path.parent.name: tomllib.loads(path.read_text(encoding="utf-8"))["project"]["name"]
        for path in (ROOT / "sdk").glob("*/pyproject.toml")
    }

    assert projects == {
        "runtime": "aigp-agentic-harness",
        "delivery": "aigp-agentic-harness-delivery",
        "testing": "aigp-agentic-harness-testing",
    }
    assert not tuple((ROOT / "blueprints").glob("**/pyproject.toml"))


def test_public_api_snapshot_is_fresh_and_explicit() -> None:
    compatibility = check_public_api_snapshot(ROOT)
    snapshot = build_public_api_snapshot(ROOT)

    assert compatibility.fresh
    assert compatibility.compatible
    assert snapshot["policy"] == "explicit-__all__"
    assert len(snapshot["modules"]) >= 600
    assert "__version__" in snapshot["modules"]["agentic_harness"]
    assert "__version__" in snapshot["modules"]["agentic_harness_delivery"]
    assert "__version__" in snapshot["modules"]["agentic_harness_testing"]


def test_publication_bundle_supports_detached_signers(tmp_path: Path) -> None:
    class FakeSigner:
        algorithm = "ECDSA_SHA_256"
        key_id = "test-key"

        def sign(self, payload: bytes) -> bytes:
            return hashlib.sha256(b"test-key:" + payload).digest()

    artifact = tmp_path / "example.whl"
    artifact.write_bytes(b"artifact")
    bundle = generate_publication_bundle(
        tmp_path / "publication",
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
        signer=FakeSigner(),
    )

    assert bundle.signed
    assert bundle.signature == "release-manifest.signature.json"
    envelope = json.loads((tmp_path / "publication" / bundle.signature).read_text())
    assert envelope["algorithm"] == "ECDSA_SHA_256"
    assert envelope["key_id"] == "test-key"


def test_artifact_only_harness_install(tmp_path: Path) -> None:
    proof = certify_distributions(ROOT, tmp_path / "artifacts")

    assert proof.passed
    assert proof.release_version == load_release_version(ROOT).value
    assert proof.isolated_imports == (
        "agentic_harness",
        "agentic_harness_delivery",
        "agentic_harness_testing",
    )
    assert all(item.typed for item in proof.distributions)
    assert all(item.sdist_rebuilt for item in proof.distributions)
    assert all(item.sdist_file_count > 0 for item in proof.distributions)
    assert len(proof.offline_install_matrix) == 3
    assert all(item.passed for item in proof.offline_install_matrix)
    assert proof.public_api_modules >= 600
    assert not proof.publication_bundle.signed
    publication = tmp_path / "artifacts" / "publication"
    assert (publication / proof.publication_bundle.sbom).is_file()
    assert (publication / proof.publication_bundle.hashes).is_file()
    assert (publication / proof.publication_bundle.manifest).is_file()
    assert (publication / proof.publication_bundle.signature_request).is_file()
