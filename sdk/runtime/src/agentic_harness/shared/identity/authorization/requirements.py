"""Canonical target identity requirements shared by control-plane capabilities."""

from __future__ import annotations

from typing import Literal

from pydantic import Field, model_validator

from agentic_harness.shared.contracts import ImmutableSchema


class TargetIdentityRequirements(ImmutableSchema):
    """Descriptive identity posture required by an invokable target."""

    target_id: str = Field(min_length=1, max_length=256)
    owner_ref: str | None = Field(default=None, min_length=1, max_length=256)
    trust_tier: str | None = Field(default=None, min_length=1, max_length=64)
    authentication: Literal["workload", "user", "delegated", "iam", "jwt"] = "workload"
    audience: str | None = Field(default=None, min_length=1, max_length=512)
    allowed_workload_refs: tuple[str, ...] = ()
    actor_binding_refs: tuple[str, ...] = ()
    credential_provider_ref: str | None = Field(default=None, min_length=1, max_length=512)
    account_id: str | None = Field(default=None, pattern=r"^[0-9]{12}$")
    region: str | None = Field(default=None, min_length=1, max_length=64)
    require_principal: bool = False
    require_agent: bool = True
    require_workload: bool = True
    require_delegation: bool = False

    @model_validator(mode="after")
    def validate_identity_posture(self) -> TargetIdentityRequirements:
        if self.authentication == "user" and not self.require_principal:
            raise ValueError("user authentication requires a principal")
        if self.authentication == "delegated" and not (
            self.require_principal and self.require_delegation
        ):
            raise ValueError("delegated authentication requires principal and delegation evidence")
        if self.credential_provider_ref and not self.require_workload:
            raise ValueError("credential providers require an authenticated workload")
        return self

    def compatible(
        self,
        *,
        workload_ref: str | None,
        actor_binding_ref: str | None,
        audience: str | None,
    ) -> bool:
        """Return discovery compatibility without authorizing invocation."""

        if self.require_workload and workload_ref is None:
            return False
        if self.allowed_workload_refs and workload_ref not in self.allowed_workload_refs:
            return False
        if self.actor_binding_refs and actor_binding_ref not in self.actor_binding_refs:
            return False
        return self.audience is None or self.audience == audience


__all__ = ["TargetIdentityRequirements"]
