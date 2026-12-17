"""Deterministic JSON Schema rendering for public certification contracts."""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

from agentic_harness_testing.contracts import (
    ApplicationAdoptionManifest,
    CapabilityManifest,
    CertificationPlan,
    ProbeResult,
    ResourceManifest,
    RunSummary,
)
from agentic_harness_testing.work_items import WorkPlan

SCHEMA_MODELS = {
    "application-adoption-manifest-v1.json": ApplicationAdoptionManifest,
    "capability-manifest-v1.json": CapabilityManifest,
    "certification-plan-v1.json": CertificationPlan,
    "probe-result-v1.json": ProbeResult,
    "resource-manifest-v1.json": ResourceManifest,
    "run-summary-v1.json": RunSummary,
    "work-plan-v1.json": WorkPlan,
}


def render_schemas() -> dict[str, str]:
    """Render canonical, newline-terminated JSON schemas."""

    return {
        filename: json.dumps(
            model.model_json_schema(),
            indent=2,
            sort_keys=True,
        )
        + "\n"
        for filename, model in SCHEMA_MODELS.items()
    }


def write_schemas(output: Path) -> tuple[Path, ...]:
    """Write all public schemas and return their paths."""

    output.mkdir(parents=True, exist_ok=True)
    rendered = render_schemas()
    paths: list[Path] = []
    for filename, payload in rendered.items():
        path = output / filename
        path.write_text(payload, encoding="utf-8")
        paths.append(path)
    return tuple(paths)


def stale_schemas(output: Path) -> tuple[str, ...]:
    """Return generated schema names whose checked-in bytes differ."""

    rendered = render_schemas()
    stale = [
        filename
        for filename, payload in rendered.items()
        if not (output / filename).is_file()
        or (output / filename).read_text(encoding="utf-8") != payload
    ]
    extra = sorted(path.name for path in output.glob("*.json") if path.name not in rendered)
    return tuple(sorted((*stale, *extra)))


def schema_manifest() -> dict[str, Any]:
    """Return stable schema names for diagnostics and packaging tests."""

    return {
        "schema_version": "1",
        "schemas": tuple(sorted(SCHEMA_MODELS)),
    }
