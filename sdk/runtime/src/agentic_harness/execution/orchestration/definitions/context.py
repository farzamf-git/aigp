"""Opaque execution context shared across orchestration boundaries."""

from __future__ import annotations

from pydantic import Field

from agentic_harness.shared.contracts import ImmutableSchema


class StepExecutionContext(ImmutableSchema):
    """Content-free journey and authority references supplied by the host."""

    journey_id: str | None = Field(default=None, min_length=1, max_length=256)
    tenant_ref: str | None = Field(default=None, min_length=1, max_length=256)
    principal_ref: str | None = Field(default=None, min_length=1, max_length=256)
    agent_ref: str | None = Field(default=None, min_length=1, max_length=256)
    workload_ref: str | None = Field(default=None, min_length=1, max_length=512)
    job_ref: str | None = Field(default=None, min_length=1, max_length=256)
    authority_ref: str | None = Field(default=None, min_length=1, max_length=256)
    authority_version: int | None = Field(default=None, ge=1)
    actor_binding_ref: str | None = Field(default=None, min_length=1, max_length=256)
    target_ref: str | None = Field(default=None, min_length=1, max_length=512)
    decision_ref: str | None = Field(default=None, min_length=1, max_length=256)
    policy_session_ref: str | None = Field(default=None, min_length=1, max_length=512)
    graph_digest: str | None = Field(default=None, pattern=r"^sha256:[0-9a-f]{64}$")
    contract_bundle_ref: str | None = Field(default=None, min_length=1, max_length=512)
    worker_build_id: str | None = Field(default=None, min_length=1, max_length=256)
    delegation_depth: int = Field(default=0, ge=0, le=32)
    trace_ref: str | None = Field(default=None, min_length=1, max_length=256)

    def as_event_attributes(self) -> dict[str, str | int]:
        """Return the allow-listed scalar projection safe for evidence."""

        return {
            key: value
            for key, value in self.model_dump(exclude_none=True).items()
            if isinstance(value, (str, int))
        }
