"""Documentation checks for execution-domain certification."""

from __future__ import annotations

from pathlib import Path

ROOT = Path(__file__).resolve().parents[4]
CAPABILITIES = (
    "agentcore_runtime",
    "inference",
    "orchestration",
    "durable",
    "memory",
    "cache",
)


def test_every_execution_capability_documents_local_and_provider_live_scope() -> None:
    for capability in CAPABILITIES:
        root = ROOT / "blueprints" / "execution" / capability
        documentation = (root / "CERTIFICATION.md").read_text().lower()

        assert "certification/manifest.json" in documentation
        assert "| local |" in documentation
        assert "| provider-live |" in documentation
        assert any(
            boundary in documentation
            for boundary in ("no aws", "no model", "provider-free", "no credentials")
        )


def test_certification_docs_and_manifests_are_linked_without_runtime_edits() -> None:
    for capability in CAPABILITIES:
        root = ROOT / "blueprints" / "execution" / capability
        assert (root / "CERTIFICATION.md").is_file()
        assert (root / "certification" / "manifest.json").is_file()
        assert (root / "certification" / "adapters.py").is_file()
