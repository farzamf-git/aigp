"""Canonical JSON rendering and persistence for work plans."""

from __future__ import annotations

import json
from pathlib import Path

from agentic_harness_testing.work_items.models import WorkPlan


def render_work_plan_json(plan: WorkPlan) -> str:
    """Render canonical, human-readable, newline-terminated JSON."""

    return (
        json.dumps(
            plan.model_dump(mode="json"),
            indent=2,
            sort_keys=True,
        )
        + "\n"
    )


def write_work_plan_json(plan: WorkPlan, path: Path) -> Path:
    """Write canonical JSON bytes and return the destination path."""

    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(render_work_plan_json(plan), encoding="utf-8")
    return path


write_work_plan = write_work_plan_json
