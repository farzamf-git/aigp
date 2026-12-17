"""Backend role declarations kept separate from provider construction."""

from __future__ import annotations

from enum import StrEnum

from pydantic import Field, model_validator

from agentic_harness.execution.cache.contracts.models import ImmutableModel


class BackendRole(StrEnum):
    """A cache responsibility, not a product or deployment choice."""

    EXACT = "exact"
    SEMANTIC_RESPONSE = "semantic-response"
    ROUTING_PROJECTION = "routing-projection"
    PROMPT_PROVIDER = "prompt-provider"


class BackendRoleBinding(ImmutableModel):
    """Content-free declaration of which adapter fulfils one cache role."""

    role: BackendRole
    backend: str = Field(min_length=1, max_length=64, pattern=r"^[a-z0-9][a-z0-9_.-]+$")
    persistent: bool
    distributed: bool


class BackendRoleBindings(ImmutableModel):
    """Validated role map used by reusable composition profiles."""

    bindings: tuple[BackendRoleBinding, ...]

    @model_validator(mode="after")
    def _roles_are_unique(self) -> BackendRoleBindings:
        roles = [binding.role for binding in self.bindings]
        if len(roles) != len(set(roles)):
            raise ValueError("cache backend roles must be unique")
        return self

    def require(self, role: BackendRole) -> BackendRoleBinding:
        """Return a configured role or fail closed."""
        for binding in self.bindings:
            if binding.role is role:
                return binding
        raise ValueError(f"cache backend role is not configured: {role.value}")
