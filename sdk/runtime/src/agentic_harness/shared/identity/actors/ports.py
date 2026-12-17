"""Ports for establishing trusted current-hop actor evidence."""

from typing import Protocol, runtime_checkable

from agentic_harness.shared.identity.actors.models import ActorBinding


@runtime_checkable
class ActorAttestor(Protocol):
    """Establish the exact agent/workload/deployment actor for the current hop."""

    def attest(self, execution_context: object) -> ActorBinding:
        """Return trusted actor evidence or raise AuthenticationError."""


__all__ = ["ActorAttestor"]
