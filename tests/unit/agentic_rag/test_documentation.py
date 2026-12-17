"""Documentation completeness and application-neutrality for Agentic RAG."""

from __future__ import annotations

from pathlib import Path

ROOT = Path(__file__).resolve().parents[3]
CAPABILITY = ROOT / "blueprints" / "execution" / "rag"
DOCUMENTS = (
    "README.md",
    "ARCHITECTURE.md",
    "BOUNDARIES.md",
    "DESIGN_PRINCIPLES.md",
    "BEST_PRACTICES.md",
    "CERTIFICATION.md",
)


def test_required_capability_documents_exist_and_are_application_neutral() -> None:
    for relative in DOCUMENTS:
        path = CAPABILITY / relative
        assert path.is_file(), relative
        text = path.read_text(encoding="utf-8")
        assert text.strip()
        assert ("mort" + "gage") not in text.casefold()

    readme = (CAPABILITY / "README.md").read_text(encoding="utf-8")
    assert "application-neutral" in readme.casefold()


def test_readme_has_concise_what_it_does_near_the_top() -> None:
    text = (CAPABILITY / "README.md").read_text(encoding="utf-8")

    assert "## What it does" in text[:2_500]
    assert "knowledge.retrieve@v1" in text
    assert "Amazon Bedrock Managed Knowledge Bases" in text
    assert "AgentCore Gateway" in text


def test_documentation_covers_required_security_and_lifecycle_controls() -> None:
    combined = "\n".join(
        (CAPABILITY / relative).read_text(encoding="utf-8") for relative in DOCUMENTS
    ).casefold()

    for required in (
        "authorization precedes optimization",
        "trusted server-side filters",
        "multi-tenancy",
        "fresh authorization",
        "abstention",
        "guardrail",
        "cloudtrail data events",
        "content revision",
        "infrastructure revision",
        "blue/green",
        "provider-neutral",
        "retrieve",
    ):
        assert required in combined
