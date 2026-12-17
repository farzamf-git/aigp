"""Canonical plan digest used by CD approval and evidence."""

from __future__ import annotations

import hashlib
import json
from typing import Any

from agentic_harness_delivery.deployment.contracts.json_values import thaw_json
from agentic_harness_delivery.deployment.contracts.plans import DeploymentPlan, TeardownPlan


def plan_digest(plan: DeploymentPlan | TeardownPlan) -> str:
    """Return a stable SHA-256 digest without credentials or resolved secrets."""
    payload: dict[str, Any] = {
        "plan_id": plan.plan_id,
        "application_id": plan.application_id,
        "mode": getattr(plan, "mode", None),
        "metadata": thaw_json(plan.metadata),
        "steps": [
            {
                "step_id": step.step_id,
                "action": step.action,
                "resource_id": step.resource.resource_id,
                "kind": step.resource.kind,
                "name": step.resource.name,
                "region": step.resource.region,
                "depends_on": step.resource.depends_on,
                "retain_on_soft": step.resource.retain_on_soft,
                "requires_drain": step.resource.requires_drain,
                "config_ref": step.resource.config_ref,
                "metadata": thaw_json(step.resource.metadata),
                "after": step.after,
            }
            for step in plan.steps
        ],
    }
    encoded = json.dumps(
        payload,
        sort_keys=True,
        separators=(",", ":"),
        allow_nan=False,
    ).encode()
    return hashlib.sha256(encoded).hexdigest()
