"""Durable-owned adapter for resuming work after an external review."""

from __future__ import annotations

from typing import Any, Protocol

from agentic_harness.execution.durable.contracts import ResumeCommand
from agentic_harness.execution.durable.replay import deterministic_digest


class ReviewResolution(Protocol):
    """Structural review result; Durable does not import the HITL package."""

    review_ref: str
    subject_ref: str
    workflow_ref: str
    decision_ref: str
    resolution_version: int
    idempotency_digest: str


class ReviewResumeCommandPort(Protocol):
    """Consumer-owned CAS or workflow command transport for durable continuation."""

    async def resume(self, command: ResumeCommand) -> Any: ...


class ReviewResumeAdapter:
    """Translate a structural review result into one durable resume command."""

    def __init__(self, command_port: ReviewResumeCommandPort) -> None:
        self._command_port = command_port

    async def resume(self, resolution: ReviewResolution) -> Any:
        """Commit a digest-bound resume through the consumer's durable backend."""

        command = ResumeCommand(
            execution_id=resolution.subject_ref,
            journey_ref=resolution.workflow_ref,
            external_ref=resolution.review_ref,
            resolution_ref=resolution.decision_ref,
            resolution_version=resolution.resolution_version,
            idempotency_key=resolution.idempotency_digest,
            request_digest=deterministic_digest(
                {
                    "execution_id": resolution.subject_ref,
                    "journey_ref": resolution.workflow_ref,
                    "external_ref": resolution.review_ref,
                    "resolution_ref": resolution.decision_ref,
                    "resolution_version": resolution.resolution_version,
                    "idempotency_digest": resolution.idempotency_digest,
                }
            ),
        )
        return await self._command_port.resume(command)


__all__ = ["ReviewResolution", "ReviewResumeAdapter", "ReviewResumeCommandPort"]
