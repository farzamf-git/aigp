"""CLI checks for deterministic, non-executing AIGP plan rendering."""

import json
from pathlib import Path

from agentic_harness_testing.cli import main

ROOT = Path(__file__).resolve().parents[4]


def test_cli_renders_full_local_plan_without_execution(capsys) -> None:
    result = main(
        [
            "plan",
            "--repository-root",
            str(ROOT),
            "--profile",
            "local",
            "--format",
            "json",
        ]
    )

    payload = json.loads(capsys.readouterr().out)
    assert result == 0
    assert payload["request"]["profile"] == "local"
    assert len(payload["probes"]) == 129
    assert {probe["phase"] for probe in payload["probes"]} == {
        "contracts",
        "architecture",
        "local",
        "integration",
    }


def test_cli_writes_selected_capability_plan(tmp_path: Path) -> None:
    output = tmp_path / "plan.txt"

    result = main(
        [
            "plan",
            "--repository-root",
            str(ROOT),
            "--profile",
            "local",
            "--capability",
            "gateway",
            "--output",
            str(output),
        ]
    )

    rendered = output.read_text(encoding="utf-8")
    assert result == 0
    assert "profile=local" in rendered
    assert "control_plane.gateway.local" in rendered
    assert "probe_count=" in rendered
