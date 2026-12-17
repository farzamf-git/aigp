"""Extensible registration profiles for protocol and enterprise admission."""

from __future__ import annotations

from dataclasses import dataclass, field

from agentic_harness.control_plane.registry.registration.manifests import (
    AgentManifest,
    ApiManifest,
    McpServerManifest,
    RegistrationManifest,
)


@dataclass(frozen=True)
class RegistrationProfile:
    """Declarative minimums applied before provider publication."""

    name: str
    require_owner: bool = False
    require_environment: bool = False
    require_data_classification: bool = False
    require_identity: bool = False
    require_contracts: bool = False
    require_telemetry: bool = False
    require_audit: bool = False
    require_health: bool = False
    require_evaluation: bool = False
    required_tags: frozenset[str] = field(default_factory=frozenset)

    def violations(self, manifest: RegistrationManifest) -> list[tuple[str, str]]:
        """Return stable ``(code, field)`` violations."""

        result: list[tuple[str, str]] = []
        requirements = manifest.requirements
        checks = (
            (self.require_owner, requirements.owner_ref, "owner_ref"),
            (self.require_environment, requirements.environment, "environment"),
            (
                self.require_data_classification,
                requirements.data_classification,
                "data_classification",
            ),
            (self.require_identity, requirements.identity, "identity"),
            (self.require_contracts, requirements.contracts, "contracts"),
            (self.require_telemetry, requirements.telemetry, "telemetry"),
            (self.require_audit, requirements.audit, "audit"),
            (self.require_health, requirements.health_ref, "health_ref"),
            (self.require_evaluation, requirements.evaluation_ref, "evaluation_ref"),
        )
        for required, value, field_name in checks:
            if required and value is None:
                result.append(("required_metadata_missing", field_name))
        for tag in sorted(self.required_tags):
            if not manifest.tags.get(tag):
                result.append(("required_tag_missing", f"tags.{tag}"))
        if isinstance(manifest, AgentManifest) and not manifest.skills:
            result.append(("agent_skill_missing", "skills"))
        if isinstance(manifest, McpServerManifest) and not manifest.tools:
            result.append(("mcp_tool_missing", "tools"))
        if isinstance(manifest, ApiManifest) and not manifest.operations:
            result.append(("api_operation_missing", "operations"))
        return result


ProtocolMinimumProfile = RegistrationProfile(name="protocol-minimum")

HarnessProductionProfile = RegistrationProfile(
    name="harness-production",
    require_owner=True,
    require_environment=True,
    require_data_classification=True,
    require_identity=True,
    require_contracts=True,
    require_telemetry=True,
    require_audit=True,
    require_health=True,
    required_tags=frozenset({"application", "environment", "owner"}),
)

__all__ = [
    "HarnessProductionProfile",
    "ProtocolMinimumProfile",
    "RegistrationProfile",
]
