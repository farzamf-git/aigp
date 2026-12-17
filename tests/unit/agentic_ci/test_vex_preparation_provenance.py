"""Preparation provenance tests for governed OCI vulnerability exceptions."""

from pathlib import Path

from agentic_harness_delivery.ci import (
    ArtifactSourceAttestation,
    bind_artifact_source_attestations,
)
from agentic_harness_delivery.ci.integrations.aws.oci import (
    ImagePreparationEvidence,
    _scan_prepared_sbom,
)


def _component(path: str) -> dict[str, object]:
    return {
        "bom-ref": "collector",
        "name": "grpc",
        "version": "v1.2.3",
        "properties": [
            {
                "name": "amazon:inspector:sbom_scanner:path",
                "value": path,
            }
        ],
    }


def test_source_attestation_binds_only_to_exact_scanner_path() -> None:
    source = ArtifactSourceAttestation(
        source="arn:aws:lambda:us-west-2:123456789012:layer:adot:1",
        component_paths=("/opt/extensions/collector",),
    )

    exact, unrelated = bind_artifact_source_attestations(
        (
            _component("/opt/extensions/collector"),
            _component("/usr/local/bin/collector"),
        ),
        (source,),
    )

    assert {
        (item["name"], item["value"])
        for item in exact["properties"]  # type: ignore[index]
    } == {
        ("amazon:inspector:sbom_scanner:path", "/opt/extensions/collector"),
        ("agentic:artifact:source", source.source),
    }
    assert unrelated == _component("/usr/local/bin/collector")


def test_oci_scanner_receives_typed_preparation_evidence(tmp_path: Path) -> None:
    source = ArtifactSourceAttestation(
        source="arn:aws:lambda:us-west-2:123456789012:layer:adot:1",
        component_paths=("/opt/extensions/collector",),
    )
    observed: dict[str, object] = {}

    def scanner(sbom_path, output_path, **kwargs):
        observed.update(
            {
                "sbom_path": sbom_path,
                "output_path": output_path,
                **kwargs,
            }
        )

    sbom_path = tmp_path / "sbom.json"
    output_path = tmp_path / "scan.json"
    client = object()
    _scan_prepared_sbom(
        scan_sbom=scanner,
        sbom_path=sbom_path,
        output_path=output_path,
        client=client,
        preparation_evidence=ImagePreparationEvidence(artifact_sources=(source,)),
    )

    assert observed == {
        "sbom_path": sbom_path,
        "output_path": output_path,
        "client": client,
        "artifact_sources": (source,),
    }


def test_oci_scanner_preserves_legacy_call_without_preparation(tmp_path: Path) -> None:
    observed: dict[str, object] = {}

    def scanner(sbom_path, output_path, **kwargs):
        observed.update(kwargs)

    _scan_prepared_sbom(
        scan_sbom=scanner,
        sbom_path=tmp_path / "sbom.json",
        output_path=tmp_path / "scan.json",
        client="inspector",
        preparation_evidence=None,
    )

    assert observed == {"client": "inspector"}
