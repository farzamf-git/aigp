"""GA AWS descriptor projection from typed registration manifests."""

from __future__ import annotations

import json
import textwrap
from typing import Any

from agentic_harness.control_plane.registry.registration.manifests import (
    AgentManifest,
    ApiManifest,
    CustomManifest,
    GatewayManifest,
    McpServerManifest,
    ModelTargetManifest,
    RegistrationManifest,
    RegistrationRequirements,
    SkillManifest,
)

# customMetadata key -> RegistrationRequirements field (the owner decision's required record metadata).
CUSTOM_METADATA_FIELDS = {
    "owner": "owner_ref",
    "owner_contact": "owner_contact",
    "use_case": "use_case_ref",
    "risk_tier": "risk_tier",
    "data_classification": "data_classification",
    "keywords": "keywords",
    "artifact_digest": "artifact_digest",
    "source_revision": "source_revision",
    "publisher": "publisher",
    "environment": "environment",
}


def aws_custom_metadata(requirements: RegistrationRequirements) -> dict[str, str]:
    """The record's ``customMetadata``: set requirements only, string values of at most 128 characters."""

    metadata: dict[str, str] = {}
    for key, field in CUSTOM_METADATA_FIELDS.items():
        value = getattr(requirements, field)
        if isinstance(value, tuple):
            value = ",".join(value)
        if value:
            metadata[key] = str(value)
    too_long = sorted(key for key, value in metadata.items() if len(value) > 128)
    if too_long:
        raise ValueError(f"customMetadata values over 128 characters: {too_long}")
    return metadata


def agent_card(manifest: AgentManifest) -> dict[str, Any]:
    """Return an A2A 0.3 agent card."""

    skills = []
    for skill in manifest.skills:
        tags = [
            f"role:{skill.role}",
            f"skill:{skill.skill_id}",
            *skill.tags,
            *([f"runtime:{manifest.runtime_arn}"] if manifest.runtime_arn else []),
        ]
        skills.append(
            {
                "id": skill.skill_id,
                "name": skill.name,
                "description": skill.description,
                "tags": list(dict.fromkeys(tags)),
            }
        )
    return {
        "protocolVersion": manifest.protocol_version,
        "name": manifest.name,
        "description": manifest.description,
        "version": manifest.version,
        "url": manifest.endpoint,
        "preferredTransport": manifest.preferred_transport,
        "capabilities": {
            "streaming": False,
            "pushNotifications": False,
            "stateTransitionHistory": False,
        },
        "defaultInputModes": list(manifest.default_input_modes),
        "defaultOutputModes": list(manifest.default_output_modes),
        "skills": skills,
    }


def aws_descriptors(manifest: RegistrationManifest) -> dict[str, Any]:
    """Project one typed manifest into the GA descriptor union."""

    if isinstance(manifest, AgentManifest):
        return {
            "a2aAgentCard": {
                "data": json.dumps(agent_card(manifest), separators=(",", ":")),
                "dataSchemaVersion": manifest.protocol_version,
            }
        }
    if isinstance(manifest, McpServerManifest):
        server = {
            "name": manifest.server_name,
            # server.json caps description at 100 characters; the record's own description keeps the full text.
            "description": textwrap.shorten(manifest.description, 100, placeholder="..."),
            "version": manifest.version,
        }
        descriptor: dict[str, Any] = {
            "data": json.dumps(server, separators=(",", ":")),
            "dataSchemaVersion": manifest.server_schema_version,
            "additionalData": {
                "tools": {
                    "data": json.dumps(
                        {"tools": list(manifest.tools)},
                        separators=(",", ":"),
                    ),
                    "dataSchemaVersion": manifest.tool_schema_version,
                }
            },
        }
        if manifest.synchronization:
            descriptor["source"] = manifest.synchronization
        return {"mcpServer": descriptor}
    if isinstance(manifest, SkillManifest):
        return {
            "agentSkillsDefinition": {
                "data": json.dumps(manifest.definition, separators=(",", ":")),
                "dataSchemaVersion": manifest.schema_version,
                "additionalData": {
                    "skillMd": {
                        "data": manifest.documentation,
                        "dataSchemaVersion": manifest.schema_version,
                    }
                },
            }
        }
    if isinstance(
        manifest,
        (GatewayManifest, ApiManifest, ModelTargetManifest, CustomManifest),
    ):
        return {
            "custom": {
                "data": json.dumps(manifest.payload, separators=(",", ":")),
            }
        }
    raise TypeError(f"unsupported registration manifest {type(manifest).__name__}")


def aws_create_record_params(
    registry_id: str,
    manifest: RegistrationManifest,
) -> dict[str, Any]:
    """Return SDK-valid ``CreateRegistryRecord`` parameters."""

    params: dict[str, Any] = {
        "registryId": registry_id,
        "name": manifest.name,
        "recordType": str(manifest.record_type),
        "descriptors": aws_descriptors(manifest),
        "recordVersion": manifest.version,
    }
    if manifest.display_name:
        params["displayName"] = manifest.display_name
    if manifest.description:
        params["description"] = manifest.description
    if manifest.tags:
        params["tags"] = dict(manifest.tags)
    metadata = aws_custom_metadata(manifest.requirements)
    if metadata:
        params["customMetadata"] = metadata
    if manifest.provenance:
        params["provenance"] = [
            {
                "relation": item.relation,
                "sourceId": item.source_id,
                "sourceType": item.source_type,
                "sourceDetails": item.source_details,
            }
            for item in manifest.provenance
        ]
    return params


def _updated_data(value: str) -> dict[str, Any]:
    return {"optionalValue": value}


def _updated_source(value: dict[str, Any]) -> dict[str, Any]:
    return {"optionalValue": value}


def aws_updated_descriptors(manifest: RegistrationManifest) -> dict[str, Any]:
    """Project descriptors into the GA ``UpdateRegistryRecord`` patch union.

    The update API is not shape-compatible with ``CreateRegistryRecord``:
    every union member and every changed nested field is wrapped in an
    ``optionalValue`` structure. Keeping this translation here prevents
    application deployment code from reproducing fragile SDK wire shapes.
    """

    created = aws_descriptors(manifest)
    if "a2aAgentCard" in created:
        value = created["a2aAgentCard"]
        fields: dict[str, Any] = {}
        if "data" in value:
            fields["data"] = _updated_data(value["data"])
        if "dataSchemaVersion" in value:
            fields["dataSchemaVersion"] = _updated_data(value["dataSchemaVersion"])
        if "source" in value:
            fields["source"] = _updated_source(value["source"])
        return {"a2aAgentCard": {"optionalValue": fields}}

    if "mcpServer" in created:
        value = created["mcpServer"]
        fields = {}
        if "data" in value:
            fields["data"] = _updated_data(value["data"])
        if "dataSchemaVersion" in value:
            fields["dataSchemaVersion"] = _updated_data(value["dataSchemaVersion"])
        if "source" in value:
            fields["source"] = _updated_source(value["source"])
        tools = (value.get("additionalData") or {}).get("tools")
        if tools:
            tool_fields: dict[str, Any] = {}
            if "data" in tools:
                tool_fields["data"] = _updated_data(tools["data"])
            if "dataSchemaVersion" in tools:
                tool_fields["dataSchemaVersion"] = _updated_data(tools["dataSchemaVersion"])
            fields["additionalData"] = {
                "optionalValue": {
                    "tools": {"optionalValue": tool_fields},
                }
            }
        return {"mcpServer": {"optionalValue": fields}}

    if "agentSkillsDefinition" in created:
        value = created["agentSkillsDefinition"]
        fields = {}
        if "data" in value:
            fields["data"] = _updated_data(value["data"])
        if "dataSchemaVersion" in value:
            fields["dataSchemaVersion"] = _updated_data(value["dataSchemaVersion"])
        skill_md = (value.get("additionalData") or {}).get("skillMd")
        if skill_md:
            skill_fields: dict[str, Any] = {}
            if "data" in skill_md:
                skill_fields["data"] = _updated_data(skill_md["data"])
            if "dataSchemaVersion" in skill_md:
                skill_fields["dataSchemaVersion"] = _updated_data(skill_md["dataSchemaVersion"])
            if "source" in skill_md:
                skill_fields["source"] = _updated_source(skill_md["source"])
            fields["additionalData"] = {
                "optionalValue": {
                    "skillMd": {"optionalValue": skill_fields},
                }
            }
        return {"agentSkillsDefinition": {"optionalValue": fields}}

    if "custom" in created:
        value = created["custom"]
        fields = {}
        if "data" in value:
            fields["data"] = _updated_data(value["data"])
        return {"custom": {"optionalValue": fields}}

    raise TypeError(f"unsupported update manifest {type(manifest).__name__}")


def aws_update_record_params(
    registry_id: str,
    record_id: str,
    manifest: RegistrationManifest,
    *,
    trigger_synchronization: bool = False,
) -> dict[str, Any]:
    """Return SDK-valid ``UpdateRegistryRecord`` parameters."""

    params: dict[str, Any] = {
        "registryId": registry_id,
        "recordId": record_id,
        "name": manifest.name,
        "description": {"optionalValue": manifest.description},
        "recordType": str(manifest.record_type),
        "descriptors": {"optionalValue": aws_updated_descriptors(manifest)},
        "recordVersion": manifest.version,
        "triggerSynchronization": trigger_synchronization,
    }
    if manifest.display_name is not None:
        params["displayName"] = {"optionalValue": manifest.display_name}
    metadata = aws_custom_metadata(manifest.requirements)
    if metadata:
        params["customMetadata"] = {"optionalValue": metadata}  # a full replacement set
    if manifest.provenance:
        params["provenance"] = [
            {
                "relation": item.relation,
                "sourceId": item.source_id,
                "sourceType": item.source_type,
                "sourceDetails": item.source_details,
            }
            for item in manifest.provenance
        ]
    return params


__all__ = [
    "agent_card",
    "CUSTOM_METADATA_FIELDS",
    "aws_create_record_params",
    "aws_custom_metadata",
    "aws_descriptors",
    "aws_update_record_params",
    "aws_updated_descriptors",
]
