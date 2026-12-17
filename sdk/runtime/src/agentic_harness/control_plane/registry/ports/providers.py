"""Provider ports for publication and discovery."""

from __future__ import annotations

from typing import Any, Protocol, runtime_checkable

from agentic_harness.control_plane.registry.registration.manifests import RegistrationManifest


@runtime_checkable
class RegistryControlPort(Protocol):
    """Control-plane operations required by registration and governance."""

    def publish(
        self,
        registry_id: str,
        manifest: RegistrationManifest,
        *,
        submit: bool = True,
    ) -> str:
        """Create or converge one record and return its record id."""

    def update_status(
        self,
        registry_id: str,
        record_id: str,
        *,
        status: str,
        reason: str,
    ) -> None:
        """Apply an explicit curation decision."""


@runtime_checkable
class RegistryDiscoveryPort(Protocol):
    """Approved-record discovery operations."""

    def search(self, query: str, *, filters: dict | None = None) -> list[dict[str, Any]]:
        """Return ranked approved records."""

    def browse(
        self,
        *,
        record_types: tuple[str, ...] = (),
        descriptor_types: tuple[str, ...] = (),
    ) -> list[dict[str, Any]]:
        """Return approved records without a natural-language query."""

    def batch_get(self, record_ids: tuple[str, ...]) -> list[dict[str, Any]]:
        """Return full records for the requested ids."""
