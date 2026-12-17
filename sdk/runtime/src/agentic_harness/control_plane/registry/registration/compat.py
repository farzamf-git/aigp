"""Compatibility specification for callers migrating to typed manifests."""

from __future__ import annotations

from dataclasses import dataclass, field

from agentic_harness.control_plane.registry.registration.manifests import (
    AgentManifest,
    AgentSkill,
    CustomManifest,
    McpServerManifest,
    RegistrationManifest,
    RegistrationRequirements,
)


@dataclass(frozen=True)
class AgentCapability:
    """Discoverable capability used to construct one A2A skill."""

    skill_id: str
    role: str
    summary: str
    keywords: list[str] = field(default_factory=list)


@dataclass(frozen=True)
class RegistryRecordSpec:
    """Legacy constructor retained while consumers adopt typed manifests."""

    name: str
    descriptor_type: str
    description: str = ""
    display_name: str | None = None
    version: str = "1.0.0"
    tags: dict[str, str] = field(default_factory=dict)
    requirements: RegistrationRequirements = field(default_factory=RegistrationRequirements)
    a2a_arn: str | None = None
    a2a_endpoint: str | None = None
    capability: AgentCapability | None = None
    mcp_tools: list[str] = field(default_factory=list)
    mcp_tool_definitions: list[dict] = field(default_factory=list)
    mcp_endpoint: str | None = None
    custom_payload: dict | None = None

    def to_manifest(self) -> RegistrationManifest:
        """Project the compatibility shape into a typed manifest."""

        descriptor = self.descriptor_type.upper()
        if descriptor == "A2A":
            capability = self.capability or AgentCapability(
                skill_id=self.name.replace("_", "-"),
                role="specialist",
                summary=self.description or f"{self.name} agent",
            )
            return AgentManifest(
                name=self.name,
                display_name=self.display_name,
                description=self.description or capability.summary,
                version=self.version,
                tags=self.tags,
                requirements=self.requirements,
                endpoint=self.a2a_endpoint or "https://agent.invalid/invocations",
                runtime_arn=self.a2a_arn or "unknown",
                skills=(
                    AgentSkill(
                        skill_id=capability.skill_id,
                        name=capability.skill_id,
                        description=capability.summary,
                        role=capability.role,
                        tags=tuple(capability.keywords),
                    ),
                ),
            )
        if descriptor == "MCP":
            definitions = self.mcp_tool_definitions or [
                {
                    "name": name,
                    "description": f"tool {name}",
                    "inputSchema": {
                        "type": "object",
                        "properties": {},
                        "additionalProperties": False,
                    },
                }
                for name in self.mcp_tools
            ]
            return McpServerManifest(
                name=self.name,
                display_name=self.display_name,
                description=self.description or f"{self.name} MCP server",
                version=self.version,
                tags=self.tags,
                requirements=self.requirements,
                server_name=self.name,
                endpoint=self.mcp_endpoint,
                tools=tuple(definitions),
            )
        if descriptor == "CUSTOM":
            return CustomManifest(
                name=self.name,
                display_name=self.display_name,
                description=self.description or f"{self.name} custom resource",
                version=self.version,
                tags=self.tags,
                requirements=self.requirements,
                payload=self.custom_payload or {"name": self.name, "description": self.description},
            )
        raise ValueError(f"unsupported compatibility descriptor type {self.descriptor_type!r}")


__all__ = ["AgentCapability", "RegistryRecordSpec"]
