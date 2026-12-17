"""Certification-manifest checks for Agentic RAG."""

from __future__ import annotations

import importlib
import json
from pathlib import Path

ROOT = Path(__file__).resolve().parents[3]
CAPABILITY = ROOT / "blueprints" / "execution" / "rag"
MANIFEST = CAPABILITY / "certification" / "manifest.json"


def test_manifest_is_canonical_application_neutral_and_complete() -> None:
    document = json.loads(MANIFEST.read_text(encoding="utf-8"))

    assert document["schema_version"] == "1"
    assert document["capability"] == "rag"
    assert document["owner"] == "aigp-agentic-harness"
    assert document["catalog_ref"] == "rag"
    assert [probe["phase"] for probe in document["probes"]] == [
        "contracts",
        "architecture",
        "local",
    ]
    assert document["provider_live_requirements"][0]["required"] is True
    assert ("mort" + "gage") not in json.dumps(document).casefold()


def test_manifest_adapter_references_are_importable_shell_free_commands() -> None:
    document = json.loads(MANIFEST.read_text(encoding="utf-8"))
    shell_tokens = {";", "&&", "||", "|", ">", "<"}

    for probe in document["probes"]:
        module_name, attribute = probe["runner_ref"].split(":", maxsplit=1)
        command = getattr(importlib.import_module(module_name), attribute)()

        assert command[:2] == ("uv", "run")
        assert command.count("pytest") == 1
        assert not shell_tokens.intersection(command)
        for raw_path in command[command.index("-q") + 1 :]:
            assert (ROOT / raw_path).is_file(), raw_path


def test_manifest_integration_edges_are_explicit_and_locally_proven() -> None:
    document = json.loads(MANIFEST.read_text(encoding="utf-8"))
    probe_ids = {probe["probe_id"] for probe in document["probes"]}
    providers = {edge["provider"] for edge in document["integration_edges"]}

    assert {
        "contracts",
        "context",
        "identity",
        "policies",
        "guardrails",
        "observability",
    } <= providers
    assert all(edge["consumer"] == "rag" for edge in document["integration_edges"])
    assert all(edge["probe_id"] in probe_ids for edge in document["integration_edges"])
