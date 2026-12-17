"""Delegated job identity and immutable run-authority models."""

from __future__ import annotations

from datetime import UTC, datetime
from enum import StrEnum
from fnmatch import fnmatchcase
from typing import Any
from uuid import uuid4

from pydantic import Field, field_validator, model_validator

from agentic_harness.shared.contracts import ImmutableSchema
from agentic_harness.shared.identity.actors.models import ActorBinding


class AuthorityStatus(StrEnum):
    ACTIVE = "active"
    PAUSED = "paused"
    REVOKED = "revoked"
    COMPLETED = "completed"
    EXPIRED = "expired"


class JobIdentity(ImmutableSchema):
    """Safe execution/delegation references; this is not an authenticated actor."""

    job_id: str
    application_id: str | None = None
    authority_id: str | None = None
    authority_version: int | None = Field(default=None, ge=1)
    policy_session_id: str = Field(default_factory=lambda: str(uuid4()))

    @field_validator("policy_session_id")
    @classmethod
    def validate_policy_session_id(cls, value: str) -> str:
        if not value or len(value) > 128 or not all(ch.isalnum() or ch == "-" for ch in value):
            raise ValueError("policy_session_id must be 1-128 alphanumeric/hyphen characters")
        return value


class ActorPermissionScope(ImmutableSchema):
    """One exact action-pattern/resource-pattern authorization pair."""

    action: str = Field(min_length=1)
    resource: str = Field(min_length=1)

    def permits(self, *, action: str, resource: str) -> bool:
        """Return whether both values match this same permission pair."""
        return fnmatchcase(action, self.action) and fnmatchcase(resource, self.resource)


class ActorScopedGrant(ImmutableSchema):
    """Authorize one exact actor through explicit action/resource scope pairs.

    ``permitted_actions`` and ``permitted_resources`` remain accepted as a
    migration input only when they can be mapped without ambiguity: one action,
    one resource, or equal-length lists paired by position. New authorities
    should issue ``permission_scopes`` directly.
    """

    actor_binding: ActorBinding
    permission_scopes: tuple[ActorPermissionScope, ...] = Field(min_length=1)
    permitted_actions: tuple[str, ...] = ()
    permitted_resources: tuple[str, ...] = ()

    @model_validator(mode="before")
    @classmethod
    def migrate_legacy_permission_lists(cls, value: Any) -> Any:
        """Convert unambiguous legacy lists into explicit scope pairs."""
        if not isinstance(value, dict):
            return value
        normalized = dict(value)
        scopes = tuple(normalized.get("permission_scopes") or ())
        actions = tuple(normalized.get("permitted_actions") or ())
        resources = tuple(normalized.get("permitted_resources") or ())
        if scopes:
            if actions or resources:
                raise ValueError(
                    "permission_scopes cannot be combined with legacy permission lists"
                )
            return normalized
        if not actions or not resources:
            raise ValueError(
                "ActorScopedGrant requires permission_scopes or both legacy permission lists"
            )
        if len(actions) == 1:
            pairs = tuple({"action": actions[0], "resource": item} for item in resources)
        elif len(resources) == 1:
            pairs = tuple({"action": item, "resource": resources[0]} for item in actions)
        elif len(actions) == len(resources):
            pairs = tuple(
                {"action": action, "resource": resource}
                for action, resource in zip(actions, resources, strict=True)
            )
        else:
            raise ValueError(
                "legacy permission lists are ambiguous; use explicit permission_scopes"
            )
        normalized["permission_scopes"] = pairs
        normalized.pop("permitted_actions", None)
        normalized.pop("permitted_resources", None)
        return normalized

    @model_validator(mode="after")
    def validate_exact_actor(self) -> ActorScopedGrant:
        if self.actor_binding.compatibility_binding:
            raise ValueError("ActorScopedGrant requires an exact ActorBinding")
        return self

    def permits(
        self,
        *,
        actor_binding: ActorBinding | None,
        action: str,
        resource: str,
    ) -> bool:
        """Return whether this exact actor grant covers the operation."""
        return self.actor_binding.matches(actor_binding) and any(
            scope.permits(action=action, resource=resource) for scope in self.permission_scopes
        )


class RunAuthority(ImmutableSchema):
    """Durable server-side job authorization. Its identifier alone grants nothing."""

    authority_id: str
    authority_version: int = Field(ge=1)
    job_id: str
    application_id: str
    tenant_id: str
    initiating_principal_key: str
    purpose: str
    consent_or_mandate_ref: str | None = None
    actor_grants: tuple[ActorScopedGrant, ...] = ()
    actor_bindings: tuple[ActorBinding, ...] = ()
    permitted_agents: tuple[str, ...] = ()
    permitted_workloads: tuple[str, ...] = ()
    permitted_actions: tuple[str, ...] = ()
    permitted_resources: tuple[str, ...] = ()
    policy_version: str | None = None
    submission_decision_id: str | None = None
    status: AuthorityStatus = AuthorityStatus.ACTIVE
    issued_at: datetime = Field(default_factory=lambda: datetime.now(UTC))
    not_before: datetime = Field(default_factory=lambda: datetime.now(UTC))
    expires_at: datetime
    revoked_at: datetime | None = None
    completed_at: datetime | None = None

    @model_validator(mode="before")
    @classmethod
    def parse_legacy_actor_lists(cls, value: Any) -> Any:
        """Materialize old independent lists as explicit compatibility bindings."""
        if not isinstance(value, dict):
            return value
        actor_grants = tuple(value.get("actor_grants") or ())
        if actor_grants:
            normalized = dict(value)
            grant_bindings = tuple(
                grant.actor_binding
                if isinstance(grant, ActorScopedGrant)
                else ActorBinding.model_validate(grant["actor_binding"])
                for grant in actor_grants
            )
            if not normalized.get("actor_bindings"):
                normalized["actor_bindings"] = grant_bindings
            return normalized
        if value.get("actor_bindings"):
            return value
        agents = tuple(value.get("permitted_agents") or ())
        workloads = tuple(value.get("permitted_workloads") or ())
        bindings: list[dict[str, Any]] = []
        if agents and workloads:
            bindings.extend(
                {
                    "agent_id": agent_id,
                    "workload_id": workload_id,
                    "compatibility_binding": True,
                }
                for agent_id in agents
                for workload_id in workloads
            )
        elif agents:
            bindings.extend(
                {
                    "agent_id": agent_id,
                    "compatibility_binding": True,
                }
                for agent_id in agents
            )
        elif workloads:
            bindings.extend(
                {
                    "workload_id": workload_id,
                    "compatibility_binding": True,
                }
                for workload_id in workloads
            )
        if not bindings:
            return value
        normalized = dict(value)
        normalized["actor_bindings"] = bindings
        return normalized

    @model_validator(mode="after")
    def validate_time_window(self) -> RunAuthority:
        if self.expires_at <= self.not_before:
            raise ValueError("RunAuthority expires_at must be after not_before")
        if self.actor_grants:
            if any(
                (
                    self.permitted_agents,
                    self.permitted_workloads,
                    self.permitted_actions,
                    self.permitted_resources,
                )
            ):
                raise ValueError("actor_grants cannot be combined with legacy authority-wide scope")
            grant_bindings = tuple(grant.actor_binding for grant in self.actor_grants)
            if self.actor_bindings != grant_bindings:
                raise ValueError("actor_bindings must exactly mirror actor_grants")
            if len(set(grant_bindings)) != len(grant_bindings):
                raise ValueError("actor_grants require one unique grant per ActorBinding")
        return self

    def next_version(self, *, now: datetime | None = None, **changes) -> RunAuthority:
        """Return authority_version+1 with ``changes`` applied."""
        now = now or datetime.now(UTC)
        successor = self.model_dump(mode="python")
        successor.update(changes)
        successor["authority_version"] = self.authority_version + 1
        successor["issued_at"] = changes.get("issued_at", now)
        return type(self).model_validate(successor)

    def revoked(self, *, now: datetime | None = None) -> RunAuthority:
        """Return a new revoked version without mutating this authority."""
        now = now or datetime.now(UTC)
        return self.next_version(
            now=now,
            status=AuthorityStatus.REVOKED,
            revoked_at=now,
        )

    def permits(
        self,
        *,
        agent_id: str | None,
        workload_id: str | None,
        actor_binding: ActorBinding | None = None,
        action: str,
        resource: str,
        now: datetime,
    ) -> bool:
        if self.status != AuthorityStatus.ACTIVE:
            return False
        if now < self.not_before or now >= self.expires_at:
            return False
        current_actor = actor_binding
        if current_actor is None and (agent_id is not None or workload_id is not None):
            current_actor = ActorBinding(
                agent_id=agent_id,
                workload_id=workload_id,
                compatibility_binding=agent_id is None or workload_id is None,
            )
        if self.actor_grants:
            return any(
                grant.permits(
                    actor_binding=current_actor,
                    action=action,
                    resource=resource,
                )
                for grant in self.actor_grants
            )
        if self.actor_bindings and not any(
            binding.matches(current_actor) for binding in self.actor_bindings
        ):
            return False
        if self.permitted_actions and not any(
            fnmatchcase(action, pattern) for pattern in self.permitted_actions
        ):
            return False
        return not self.permitted_resources or any(
            fnmatchcase(resource, pattern) for pattern in self.permitted_resources
        )


__all__ = [
    "ActorPermissionScope",
    "ActorScopedGrant",
    "AuthorityStatus",
    "JobIdentity",
    "RunAuthority",
]
