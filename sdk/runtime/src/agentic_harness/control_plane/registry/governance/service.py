"""Provider-neutral Registry curation use cases."""

from __future__ import annotations

from agentic_harness.control_plane.registry.core.lifecycle import RegistryRecordStatus
from agentic_harness.control_plane.registry.ports.providers import RegistryControlPort


class RegistryGovernance:
    """Apply explicit curation decisions without owning policy evaluation."""

    def __init__(self, control: RegistryControlPort) -> None:
        self._control = control

    def approve(self, registry_id: str, record_id: str, *, reason: str) -> None:
        self._control.update_status(
            registry_id,
            record_id,
            status=RegistryRecordStatus.APPROVED,
            reason=reason,
        )

    def reject(self, registry_id: str, record_id: str, *, reason: str) -> None:
        self._control.update_status(
            registry_id,
            record_id,
            status=RegistryRecordStatus.REJECTED,
            reason=reason,
        )

    def deprecate(self, registry_id: str, record_id: str, *, reason: str) -> None:
        self._control.update_status(
            registry_id,
            record_id,
            status=RegistryRecordStatus.DEPRECATED,
            reason=reason,
        )


__all__ = ["RegistryGovernance"]
