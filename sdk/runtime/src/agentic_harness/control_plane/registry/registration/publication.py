"""Provider-neutral registration publication use cases."""

from __future__ import annotations

from agentic_harness.control_plane.registry.ports.providers import RegistryControlPort
from agentic_harness.control_plane.registry.registration.admission import RegistryAdmission
from agentic_harness.control_plane.registry.registration.manifests import RegistrationManifest


class RegistryPublicationService:
    """Admit typed manifests before delegating persistence to a provider.

    Admission belongs to the registration/application layer. AWS providers own
    only service projection and lifecycle mechanics, so alternate providers can
    reuse the same enterprise registration profile.
    """

    def __init__(
        self,
        control: RegistryControlPort,
        admission: RegistryAdmission | None = None,
    ) -> None:
        self._control = control
        self._admission = admission or RegistryAdmission()

    def publish(
        self,
        registry_id: str,
        manifest: RegistrationManifest,
        *,
        submit: bool = True,
    ) -> str:
        """Validate and converge one registration intent."""

        self._admission.require(manifest)
        return self._control.publish(registry_id, manifest, submit=submit)

    def publish_all(
        self,
        registry_id: str,
        manifests: tuple[RegistrationManifest, ...],
        *,
        submit: bool = True,
    ) -> tuple[str, ...]:
        """Validate the complete set before applying any provider mutation."""

        for manifest in manifests:
            self._admission.require(manifest)
        return tuple(
            self._control.publish(registry_id, manifest, submit=submit) for manifest in manifests
        )


__all__ = ["RegistryPublicationService"]
