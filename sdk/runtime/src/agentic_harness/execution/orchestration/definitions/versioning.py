"""Durable execution bindings and compatibility checks."""

from __future__ import annotations

from enum import StrEnum

from pydantic import Field

from agentic_harness.shared.contracts import ImmutableSchema


class CompatibilityDecision(StrEnum):
    """How a durable execution may interact with a changed graph."""

    REPLAY_COMPATIBLE = "replay_compatible"
    CONTINUE_AS_NEW = "continue_as_new"
    INCOMPATIBLE = "incompatible"


class ExecutionBinding(ImmutableSchema):
    """Immutable identifiers recorded beside durable workflow history."""

    graph_name: str = Field(min_length=1, max_length=256)
    graph_version: str = Field(min_length=1, max_length=128)
    graph_digest: str = Field(pattern=r"^sha256:[0-9a-f]{64}$")
    contract_bundle_ref: str = Field(min_length=1, max_length=512)
    authority_version: int = Field(ge=1)
    adapter_version: str = Field(min_length=1, max_length=128)
    worker_build_id: str = Field(min_length=1, max_length=256)
    policy_session_ref: str = Field(min_length=1, max_length=512)


def assess_execution_compatibility(
    recorded: ExecutionBinding,
    candidate: ExecutionBinding,
) -> CompatibilityDecision:
    """Return a conservative durable replay decision.

    Exact bindings are replay compatible. A graph-version or worker-build
    change with stable contracts and authority must continue as new. Contract,
    authority, adapter, graph identity, or policy-session changes are rejected.
    """

    immutable_fields = (
        "graph_name",
        "contract_bundle_ref",
        "authority_version",
        "adapter_version",
        "policy_session_ref",
    )
    if any(getattr(recorded, field) != getattr(candidate, field) for field in immutable_fields):
        return CompatibilityDecision.INCOMPATIBLE
    if recorded == candidate:
        return CompatibilityDecision.REPLAY_COMPATIBLE
    if (
        recorded.graph_version == candidate.graph_version
        and recorded.graph_digest != candidate.graph_digest
    ):
        return CompatibilityDecision.INCOMPATIBLE
    if (
        recorded.graph_version != candidate.graph_version
        or recorded.worker_build_id != candidate.worker_build_id
    ):
        return CompatibilityDecision.CONTINUE_AS_NEW
    return CompatibilityDecision.INCOMPATIBLE


__all__ = [
    "CompatibilityDecision",
    "ExecutionBinding",
    "assess_execution_compatibility",
]
