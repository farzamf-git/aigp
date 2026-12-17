"""Privacy-safe identity evidence shared by AIGP telemetry consumers."""

from __future__ import annotations

from collections.abc import Iterator
from contextlib import contextmanager
from contextvars import ContextVar
from typing import Any, Protocol, runtime_checkable

from pydantic import Field

from agentic_harness.shared.contracts import ImmutableSchema


class IdentityEvidence(ImmutableSchema):
    """Opaque references that join identity, authorization, and trace evidence.

    Values are references only: never tokens, claims, email addresses, names, or
    other principal attributes. High-cardinality values belong on spans/events
    and durable audit records, never metric dimensions.
    """

    principal_ref: str | None = Field(default=None, min_length=1, max_length=256)
    tenant_ref: str | None = Field(default=None, min_length=1, max_length=256)
    principal_type: str | None = Field(default=None, min_length=1, max_length=64)
    auth_profile: str | None = Field(default=None, min_length=1, max_length=64)
    auth_strength: str | None = Field(default=None, min_length=1, max_length=64)
    application_ref: str | None = Field(default=None, min_length=1, max_length=256)
    job_ref: str | None = Field(default=None, min_length=1, max_length=256)
    authority_ref: str | None = Field(default=None, min_length=1, max_length=256)
    authority_version: int | None = Field(default=None, ge=1)
    policy_session_ref: str | None = Field(default=None, min_length=1, max_length=256)
    agent_ref: str | None = Field(default=None, min_length=1, max_length=256)
    workload_ref: str | None = Field(default=None, min_length=1, max_length=2048)
    runtime_ref: str | None = Field(default=None, min_length=1, max_length=2048)
    actor_binding_ref: str | None = Field(default=None, min_length=1, max_length=256)
    target_ref: str | None = Field(default=None, min_length=1, max_length=512)
    target_type: str | None = Field(default=None, min_length=1, max_length=64)
    decision_ref: str | None = Field(default=None, min_length=1, max_length=256)
    policy_ref: str | None = Field(default=None, min_length=1, max_length=256)
    policy_mode: str | None = Field(default=None, min_length=1, max_length=64)
    contract_ref: str | None = Field(default=None, min_length=1, max_length=256)
    release_ref: str | None = Field(default=None, min_length=1, max_length=256)

    def as_span_attributes(self) -> dict[str, str | int]:
        """Return the stable, backend-neutral identity correlation vocabulary."""

        values: dict[str, str | int | None] = {
            "agentic.identity.principal.ref": self.principal_ref,
            "agentic.identity.tenant.ref": self.tenant_ref,
            "agentic.identity.principal.type": self.principal_type,
            "agentic.identity.auth.profile": self.auth_profile,
            "agentic.identity.auth.strength": self.auth_strength,
            "agentic.application.ref": self.application_ref,
            "agentic.job.ref": self.job_ref,
            "agentic.authority.ref": self.authority_ref,
            "agentic.authority.version": self.authority_version,
            "agentic.policy_session.ref": self.policy_session_ref,
            "gen_ai.agent.id": self.agent_ref,
            "agentic.workload.ref": self.workload_ref,
            "agentic.runtime.ref": self.runtime_ref,
            "agentic.actor_binding.ref": self.actor_binding_ref,
            "agentic.target.ref": self.target_ref,
            "agentic.target.type": self.target_type,
            "agentic.authorization.decision.ref": self.decision_ref,
            "agentic.policy.ref": self.policy_ref,
            "agentic.policy.mode": self.policy_mode,
            "agentic.contract.ref": self.contract_ref,
            "service.version": self.release_ref,
        }
        return {key: value for key, value in values.items() if value is not None}

    def as_log_fields(self) -> dict[str, str | int]:
        """Return flat names for structured logs and completeness evaluation."""

        values: dict[str, str | int | None] = {
            "principal_ref": self.principal_ref,
            "tenant_ref": self.tenant_ref,
            "principal_type": self.principal_type,
            "auth_profile": self.auth_profile,
            "auth_strength": self.auth_strength,
            "application_ref": self.application_ref,
            "job_ref": self.job_ref,
            "authority_ref": self.authority_ref,
            "authority_version": self.authority_version,
            "policy_session_ref": self.policy_session_ref,
            "agent_ref": self.agent_ref,
            "workload_ref": self.workload_ref,
            "runtime_ref": self.runtime_ref,
            "actor_binding_ref": self.actor_binding_ref,
            "target_ref": self.target_ref,
            "target_type": self.target_type,
            "decision_ref": self.decision_ref,
            "policy_ref": self.policy_ref,
            "policy_mode": self.policy_mode,
            "contract_ref": self.contract_ref,
            "release_ref": self.release_ref,
        }
        return {key: value for key, value in values.items() if value is not None}

    def with_overrides(self, **values: Any) -> IdentityEvidence:
        """Return evidence enriched at the current boundary."""

        return self.model_copy(update={key: value for key, value in values.items() if value})


@runtime_checkable
class IdentityEvidenceProvider(Protocol):
    """Resolves current safe identity evidence without exposing credentials."""

    def __call__(self) -> IdentityEvidence | None: ...


_CURRENT_IDENTITY_EVIDENCE: ContextVar[IdentityEvidence | None] = ContextVar(
    "agentic_identity_evidence",
    default=None,
)


def current_identity_evidence() -> IdentityEvidence | None:
    """Return identity evidence attached to the current async execution."""

    return _CURRENT_IDENTITY_EVIDENCE.get()


@contextmanager
def identity_evidence_scope(evidence: IdentityEvidence | None) -> Iterator[None]:
    """Attach safe evidence to nested spans/events and restore prior context."""

    token = _CURRENT_IDENTITY_EVIDENCE.set(evidence)
    try:
        yield
    finally:
        _CURRENT_IDENTITY_EVIDENCE.reset(token)
