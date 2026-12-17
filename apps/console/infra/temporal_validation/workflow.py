"""Generic validation workflow; no application business source is imported."""

from __future__ import annotations

import hashlib
from datetime import timedelta

from temporalio import activity, workflow
from temporalio.common import VersioningBehavior


@activity.defn(name="aigp_validation_step")
async def validation_step(scope_ref: str) -> dict:
    if scope_ref not in {"application-environment:validation-a", "application-environment:validation-b"}:
        raise ValueError("Validation scope is not approved")
    return {"scope_ref": scope_ref, "digest": hashlib.sha256(scope_ref.encode()).hexdigest()}


@workflow.defn(name="AIGPValidationWorkflow", versioning_behavior=VersioningBehavior.PINNED)
class AIGPValidationWorkflow:
    def __init__(self):
        self.state = "STARTING"
        self.finished = False

    @workflow.run
    async def run(self, scope_ref: str) -> dict:
        result = await workflow.execute_activity(
            validation_step, scope_ref, start_to_close_timeout=timedelta(seconds=10),
        )
        self.state = "WAITING"
        await workflow.wait_condition(lambda: self.finished)
        self.state = "COMPLETE"
        return result

    @workflow.query(name="aigp_status")
    def status(self) -> dict:
        return {"state": self.state}

    @workflow.signal(name="finish")
    def finish(self):
        self.finished = True
