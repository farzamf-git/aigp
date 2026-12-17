"""Confined and atomic governed-CI evidence workspace tests."""

import pytest

from agentic_harness_delivery.ci import ReleaseEvidenceWorkspace


def test_external_evidence_is_published_atomically(tmp_path) -> None:
    workspace = ReleaseEvidenceWorkspace(tmp_path / "release")

    with workspace.staged_file("containers/runtime/sbom.json") as (staging, final):
        assert not final.exists()
        staging.write_text('{"bomFormat":"CycloneDX"}\n', encoding="utf-8")

    assert final.read_text(encoding="utf-8") == '{"bomFormat":"CycloneDX"}\n'


def test_missing_external_evidence_is_not_published(tmp_path) -> None:
    workspace = ReleaseEvidenceWorkspace(tmp_path / "release")

    with pytest.raises(RuntimeError, match="did not create"):
        with workspace.staged_file("containers/runtime/sbom.json"):
            pass

    assert not workspace.path("containers", "runtime", "sbom.json").exists()
