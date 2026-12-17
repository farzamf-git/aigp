"""Workflow continuation port; Durable owns concrete engine integration."""

from __future__ import annotations

from typing import Protocol

from agentic_harness.governance.hitl.contracts import ReviewResumeAcceptance, ReviewResumeRequest


class ReviewResumePort(Protocol):
    """Resume a paused durable workflow after an atomic review decision."""

    async def resume(self, request: ReviewResumeRequest) -> ReviewResumeAcceptance: ...
