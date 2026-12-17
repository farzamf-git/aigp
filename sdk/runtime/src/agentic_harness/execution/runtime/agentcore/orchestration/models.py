"""Typed, privacy-safe contracts for one governed orchestration step."""

from __future__ import annotations

from enum import StrEnum
from typing import Literal

from pydantic import Field, model_validator

from agentic_harness.execution.orchestration.definitions import ExecutionBinding
from agentic_harness.shared.contracts import ImmutableSchema

_DIGEST_PATTERN = r"^(?:sha256:)?[0-9a-f]{64}$"


class OrchestrationStepStatus(StrEnum):
    """Terminal outcome of one Runtime-hosted orchestration step."""

    COMPLETED = "completed"
    SKIPPED = "skipped"


class ExecuteOrchestrationStepCommand(ImmutableSchema):
    """Reference-only command for exactly one governed Runtime step.

    The contract intentionally has no free-form payload, credential, token,
    prompt, document, applicant, or tool-result field. Owning stores resolve
    the opaque references after authorization.
    """

    schema_id: Literal[
        "agentic.runtime.orchestration-step.command@v1",
        "agentic.runtime.orchestration-step.command@v2",
    ] = (
        "agentic.runtime.orchestration-step.command@v1"
    )
    execution_ref: str = Field(min_length=1, max_length=256)
    application_ref: str = Field(min_length=1, max_length=256)
    step_id: str = Field(min_length=1, max_length=128, pattern=r"^[a-z][a-z0-9_-]*$")
    operation: str = Field(min_length=1, max_length=256)
    input_ref: str = Field(min_length=1, max_length=512)
    input_digest: str = Field(pattern=_DIGEST_PATTERN)
    authority_ref: str = Field(min_length=1, max_length=256)
    authority_version: int = Field(ge=1)
    target_ref: str = Field(min_length=1, max_length=256)
    plan_version: str = Field(min_length=1, max_length=128)
    journey_ref: str = Field(min_length=1, max_length=256)
    attempt: int = Field(ge=1)
    execution_binding: ExecutionBinding | None = None

    @model_validator(mode="after")
    def _v2_requires_execution_binding(self) -> ExecuteOrchestrationStepCommand:
        if (
            self.schema_id == "agentic.runtime.orchestration-step.command@v2"
            and self.execution_binding is None
        ):
            raise ValueError("orchestration-step command v2 requires execution_binding")
        return self


class OrchestrationStepResult(ImmutableSchema):
    """Bounded result from one Runtime step.

    Business data remains in the application store. Temporal receives only
    status, digests, and opaque evidence/output references.
    """

    schema_id: Literal["agentic.runtime.orchestration-step.result@v1"] = (
        "agentic.runtime.orchestration-step.result@v1"
    )
    execution_ref: str = Field(min_length=1, max_length=256)
    application_ref: str = Field(min_length=1, max_length=256)
    step_id: str = Field(min_length=1, max_length=128)
    attempt: int = Field(ge=1)
    status: OrchestrationStepStatus
    application_status: str = Field(min_length=1, max_length=128)
    authority_version: int = Field(ge=1)
    output_ref: str | None = Field(default=None, min_length=1, max_length=512)
    output_digest: str | None = Field(default=None, pattern=_DIGEST_PATTERN)
    evidence_refs: tuple[str, ...] = Field(default=(), max_length=32)

    @model_validator(mode="after")
    def _output_is_complete(self) -> OrchestrationStepResult:
        if (self.output_ref is None) != (self.output_digest is None):
            raise ValueError("output_ref and output_digest must be supplied together")
        return self


__all__ = [
    "ExecuteOrchestrationStepCommand",
    "OrchestrationStepResult",
    "OrchestrationStepStatus",
]
