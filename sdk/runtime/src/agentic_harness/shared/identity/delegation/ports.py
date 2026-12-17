"""Ports for durable delegated authority."""

from typing import Protocol, runtime_checkable

from agentic_harness.shared.identity.delegation.models import RunAuthority


@runtime_checkable
class RunAuthorityStore(Protocol):
    def get(self, authority_id: str, version: int | None = None) -> RunAuthority | None:
        """Load an exact or latest authority version."""

    def put(self, authority: RunAuthority) -> None:
        """Conditionally create one immutable authority version."""

    def revoke(self, authority_id: str, *, reason: str | None = None) -> RunAuthority:
        """Append and return a new revoked successor."""

    def bump_version(self, authority_id: str, **changes) -> RunAuthority:
        """Append and return authority_version+1 with changes."""


__all__ = ["RunAuthorityStore"]
