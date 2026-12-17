"""Scoped service authority for system-owned background workloads."""

from __future__ import annotations

from collections.abc import Iterator
from contextlib import contextmanager
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from uuid import uuid4

from agentic_harness.shared.identity.actors.models import ActorBinding
from agentic_harness.shared.identity.authentication.inbound import authenticate_workload
from agentic_harness.shared.identity.context import IdentityContext, identity_scope
from agentic_harness.shared.identity.delegation.models import (
    ActorPermissionScope,
    ActorScopedGrant,
    JobIdentity,
    RunAuthority,
)
from agentic_harness.shared.identity.delegation.ports import RunAuthorityStore
from agentic_harness.shared.identity.errors import AuthorityResolutionError


@dataclass(frozen=True, slots=True)
class SystemAuthorityPolicy:
    """Application-supplied scope for one reusable system workload."""

    purpose: str
    tenant_id: str
    permitted_agents: tuple[str, ...]
    permitted_workloads: tuple[str, ...]
    policy_version: str
    permitted_actions: tuple[str, ...] = ()
    permitted_resources: tuple[str, ...] = ()
    permissions: tuple[ActorPermissionScope, ...] = ()
    ttl_seconds: int = 900

    def __post_init__(self) -> None:
        if not self.purpose or not self.tenant_id or not self.policy_version:
            raise ValueError("system authority policy requires purpose, tenant, and version")
        if not 1 <= self.ttl_seconds <= 3600:
            raise ValueError("system authority ttl_seconds must be between 1 and 3600")
        if not self.permitted_agents or not self.permitted_workloads:
            raise ValueError("system authority policy requires exact agent and workload scope")
        if self.permissions and (self.permitted_actions or self.permitted_resources):
            raise ValueError(
                "system authority policy cannot combine exact permissions with legacy lists"
            )
        if not self.permissions and (not self.permitted_actions or not self.permitted_resources):
            raise ValueError("system authority policy requires action and resource scope")
        self.resolved_permission_scopes()

    def resolved_permission_scopes(self) -> tuple[ActorPermissionScope, ...]:
        """Materialize explicit least-privilege action/resource pairs.

        A single action or resource may be paired with every value on the other
        side. Equal-length collections are paired by position. Other
        many-to-many inputs are ambiguous and fail closed.
        """

        if self.permissions:
            return self.permissions
        actions = self.permitted_actions
        resources = self.permitted_resources
        if len(actions) == 1:
            pairs = ((actions[0], resource) for resource in resources)
        elif len(resources) == 1:
            pairs = ((action, resources[0]) for action in actions)
        elif len(actions) == len(resources):
            pairs = zip(actions, resources, strict=True)
        else:
            raise ValueError(
                "system authority action/resource scope is ambiguous; "
                "use one shared action, one shared resource, or equal-length paired inputs"
            )
        return tuple(
            ActorPermissionScope(action=action, resource=resource) for action, resource in pairs
        )


class SystemWorkloadAuthorityScope:
    """Issue, bind, and revoke a least-privilege authority for system work."""

    def __init__(
        self,
        *,
        base_identity: IdentityContext,
        agent_id: str,
        policy: SystemAuthorityPolicy,
        store: RunAuthorityStore | None = None,
        enforce_authority: bool = True,
        authority_namespace: str | None = None,
        completion_reason: str = "system_work_completed",
        clock=lambda: datetime.now(UTC),
        id_factory=lambda: uuid4().hex,
    ) -> None:
        if base_identity.workload is None:
            raise AuthorityResolutionError("system workload identity is required")
        self._base_identity = base_identity
        self._agent_id = agent_id
        self._policy = policy
        self._store = store
        self._enforce_authority = enforce_authority
        self._authority_namespace = authority_namespace or agent_id
        self._completion_reason = completion_reason
        self._clock = clock
        self._id_factory = id_factory

    @contextmanager
    def bind(self) -> Iterator[IdentityContext]:
        """Bind one isolated job identity and revoke its authority on exit."""

        workload = self._base_identity.workload
        if workload is None:  # defensive: constructor already validates.
            raise AuthorityResolutionError("system workload identity is required")
        agent = self._base_identity.agent
        if agent is None or agent.agent_id != self._agent_id:
            raise AuthorityResolutionError(
                "system workload requires the exact configured logical agent identity"
            )
        if self._agent_id not in self._policy.permitted_agents:
            raise AuthorityResolutionError(
                "system workload agent is outside the configured authority scope"
            )
        if workload.workload_id not in self._policy.permitted_workloads:
            raise AuthorityResolutionError(
                "system workload identity is outside the configured authority scope"
            )
        principal = authenticate_workload(
            workload,
            allowed_workload_ids=(workload.workload_id,),
            security_domain_id=self._policy.tenant_id,
        )
        suffix = self._id_factory()
        job_id = f"{self._authority_namespace}-{suffix}"
        application_id = f"{self._authority_namespace}-{suffix}"
        authority_id = (
            f"ra-{self._authority_namespace}-{suffix}" if self._enforce_authority else None
        )
        if self._enforce_authority and self._store is None:
            raise AuthorityResolutionError("enforced system workload authority requires a store")

        if authority_id is not None and self._store is not None:
            now = self._clock()
            actor_binding = ActorBinding.from_identities(agent, workload)
            if actor_binding is None or actor_binding.compatibility_binding:
                raise AuthorityResolutionError(
                    "system workload authority requires an exact agent/workload binding"
                )
            actor_grant = ActorScopedGrant(
                actor_binding=actor_binding,
                permission_scopes=self._policy.resolved_permission_scopes(),
            )
            self._store.put(
                RunAuthority(
                    authority_id=authority_id,
                    authority_version=1,
                    job_id=job_id,
                    application_id=application_id,
                    tenant_id=self._policy.tenant_id,
                    initiating_principal_key=principal.subject_key,
                    purpose=self._policy.purpose,
                    actor_grants=(actor_grant,),
                    actor_bindings=(actor_binding,),
                    policy_version=self._policy.policy_version,
                    issued_at=now,
                    not_before=now,
                    expires_at=now + timedelta(seconds=self._policy.ttl_seconds),
                )
            )

        scoped = self._base_identity.model_copy(
            update={"principal": principal, "job": None}
        ).with_job(
            JobIdentity(
                job_id=job_id,
                application_id=application_id,
                authority_id=authority_id,
                authority_version=1 if authority_id else None,
            )
        )
        try:
            with identity_scope(scoped):
                yield scoped
        finally:
            if authority_id is not None and self._store is not None:
                self._store.revoke(authority_id, reason=self._completion_reason)


__all__ = ["SystemAuthorityPolicy", "SystemWorkloadAuthorityScope"]
