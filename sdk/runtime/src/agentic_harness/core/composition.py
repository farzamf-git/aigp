"""Application composition of adoption, integrations, and execution scope."""

from __future__ import annotations

from collections.abc import Callable

from agentic_harness.core.adoption import AdoptionStage, CapabilityAdoption, HarnessApplication
from agentic_harness.core.execution import ExecutionBinder, HarnessExecutionScope
from agentic_harness.core.integrations import (
    IDENTITY_OBSERVABILITY_INTEGRATION,
    IdentityObservabilityBridge,
    IntegrationDefinition,
    IntegrationRegistry,
)


class HarnessComposition:
    """Small application-composition root; not a service locator or DI framework."""

    def __init__(self, application: HarnessApplication) -> None:
        self.application = application
        unavailable = set(application.unavailable_imports())
        self._adoptions = {
            capability.name: CapabilityAdoption(
                capability=capability.name,
                installed=capability.import_name not in unavailable,
            )
            for capability in application.profile.capabilities
        }
        self.integrations = IntegrationRegistry(application)

    def adoption(self, capability: str) -> CapabilityAdoption:
        try:
            return self._adoptions[capability]
        except KeyError as exc:
            raise ValueError(f"Capability is not selected: {capability}") from exc

    def advance(self, capability: str, stage: AdoptionStage) -> CapabilityAdoption:
        current = self.adoption(capability)
        if not current.installed:
            raise RuntimeError(f"Capability is not installed: {capability}")
        if current.at_least(stage):
            return current
        updated = CapabilityAdoption.through(capability, stage)
        self._adoptions[capability] = updated
        return updated

    def require_adoption(self, minimum_stage: AdoptionStage = AdoptionStage.WIRED) -> None:
        incomplete = tuple(
            adoption.capability
            for adoption in self._adoptions.values()
            if not adoption.at_least(minimum_stage)
        )
        if incomplete:
            raise RuntimeError(
                f"AIGP capabilities have not reached {minimum_stage.value}: "
                + ", ".join(incomplete)
            )
        self.integrations.require_valid()

    def declare_integration(self, definition: IntegrationDefinition) -> None:
        """Declare one application-required cross-capability adapter."""

        self.integrations.declare_definition(definition)

    def register_identity_observability_bridge(
        self,
        *,
        bridge: IdentityObservabilityBridge | None = None,
        factory: Callable[[], IdentityObservabilityBridge] | None = None,
        required: bool = True,
    ) -> None:
        self.integrations.declare(
            IDENTITY_OBSERVABILITY_INTEGRATION,
            consumer="observability",
            provider="identity",
            required=required,
        )
        self.integrations.register(
            IDENTITY_OBSERVABILITY_INTEGRATION,
            consumer="observability",
            provider="identity",
            adapter=bridge,
            factory=factory,
        )

    def execution_scope(
        self,
        *,
        binders: tuple[ExecutionBinder, ...] = (),
    ) -> HarnessExecutionScope:
        bridge = self.integrations.resolve(
            IDENTITY_OBSERVABILITY_INTEGRATION,
            consumer="observability",
            provider="identity",
        )
        if not isinstance(bridge, IdentityObservabilityBridge):
            raise TypeError(
                "identity-observability integration must resolve to IdentityObservabilityBridge"
            )
        return HarnessExecutionScope(bridge, binders=binders)

    def manifest_v2(self) -> dict[str, object]:
        return self.application.manifest_v2(
            adoptions=self._adoptions.values(),
            integrations=self.integrations.statuses(),
        )
