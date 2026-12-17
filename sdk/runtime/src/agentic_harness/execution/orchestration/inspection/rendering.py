"""Deterministic graph exports for reviews and release evidence."""

from __future__ import annotations

import json
import re

from agentic_harness.execution.orchestration.definitions import OrchestrationPlan
from agentic_harness.shared.contracts import ImmutableSchema


class GraphDiff(ImmutableSchema):
    """Stable graph-contract difference without application payloads."""

    before_digest: str
    after_digest: str
    added_steps: tuple[str, ...] = ()
    removed_steps: tuple[str, ...] = ()
    changed_steps: tuple[str, ...] = ()
    plan_metadata_changed: bool = False

    @property
    def changed(self) -> bool:
        return bool(
            self.added_steps
            or self.removed_steps
            or self.changed_steps
            or self.plan_metadata_changed
        )


def diff_plans(before: OrchestrationPlan, after: OrchestrationPlan) -> GraphDiff:
    """Return a deterministic semantic diff of two canonical manifests."""

    before_manifest = before.canonical_manifest()
    after_manifest = after.canonical_manifest()
    before_steps = {
        str(step["id"]): step for step in before_manifest["steps"]  # type: ignore[index]
    }
    after_steps = {
        str(step["id"]): step for step in after_manifest["steps"]  # type: ignore[index]
    }
    before_ids = set(before_steps)
    after_ids = set(after_steps)
    common = before_ids & after_ids
    metadata_keys = (
        "schema_version",
        "name",
        "version",
        "allowed_targets",
        "execution_limits",
        "coordination",
        "durable_compatibility",
    )
    return GraphDiff(
        before_digest=before.digest,
        after_digest=after.digest,
        added_steps=tuple(sorted(after_ids - before_ids)),
        removed_steps=tuple(sorted(before_ids - after_ids)),
        changed_steps=tuple(
            sorted(
                step_id
                for step_id in common
                if _canonical(before_steps[step_id]) != _canonical(after_steps[step_id])
            )
        ),
        plan_metadata_changed=any(
            _canonical(before_manifest[key]) != _canonical(after_manifest[key])
            for key in metadata_keys
        ),
    )


def render_mermaid(plan: OrchestrationPlan) -> str:
    """Render the canonical graph as a review-friendly Mermaid flowchart."""

    lines = [
        "flowchart TD",
        f'  %% {plan.name}@{plan.version} {plan.digest}',
    ]
    for step in plan.graph.steps:
        node = _node_id(step.id)
        label = step.id.replace('"', "'")
        shape = f'{{{{"{label}"}}}}' if step.terminal else f'["{label}"]'
        lines.append(f"  {node}{shape}")
    for step in plan.graph.steps:
        for dependency in step.depends_on:
            label_parts = []
            if step.condition_ref:
                label_parts.append(step.condition_ref)
            if step.join.mode.value != "all":
                join = step.join.mode.value
                if step.join.quorum is not None:
                    join = f"{join}:{step.join.quorum}"
                label_parts.append(join)
            label = f'|"{", ".join(label_parts)}"|' if label_parts else ""
            lines.append(f"  {_node_id(dependency)} -->{label} {_node_id(step.id)}")
    return "\n".join(lines) + "\n"


def _node_id(value: str) -> str:
    return "n_" + re.sub(r"[^A-Za-z0-9_]", "_", value)


def _canonical(value: object) -> str:
    return json.dumps(value, sort_keys=True, separators=(",", ":"))


__all__ = ["GraphDiff", "diff_plans", "render_mermaid"]
