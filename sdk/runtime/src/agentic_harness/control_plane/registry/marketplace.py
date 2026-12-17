"""Owner-local catalogue metadata, independent of rendering and deployment.

An asset manifest is a description. Approval, current access and application
admission belong to their respective owners and are never inferred from it.
"""

from __future__ import annotations

from typing import Annotated, Literal

from pydantic import Field, JsonValue, model_validator

from agentic_harness.shared.contracts import ImmutableSchema

AssetRef = Annotated[str, Field(pattern=r"^asset:[A-Za-z0-9_.:-]+$", max_length=256)]
Digest = Annotated[str, Field(pattern=r"^sha256:[0-9a-f]{64}$")]
Version = Annotated[str, Field(pattern=r"^[0-9]+\.[0-9]+\.[0-9]+$", max_length=64)]
Reference = Annotated[str, Field(min_length=1, max_length=512, pattern=r"^[A-Za-z0-9_.:/@+-]+$")]
AssetKind = Literal["project_template", "component", "workflow", "evaluation_pack", "configuration_pack", "framework_adapter"]
AssetLifecycle = Literal["draft", "submitted", "quarantined", "approved", "deprecated", "revoked"]


class AssetDependency(ImmutableSchema):
    asset_ref: AssetRef
    version: Version
    manifest_digest: Digest
    optional: bool = False


class ArtifactDescriptor(ImmutableSchema):
    artifact_ref: Reference
    digest: Digest
    size_bytes: int = Field(ge=1, le=1_048_576, strict=True)
    media_type: Literal["application/vnd.aigp.template.v1+json"] = "application/vnd.aigp.template.v1+json"


class AssetProvenance(ImmutableSchema):
    source_repository_ref: Reference
    source_revision: str = Field(min_length=1, max_length=256)
    builder_ref: Reference
    signature_ref: Reference
    attestation_ref: Reference
    subject_digest: Digest


class AdapterFeatures(ImmutableSchema):
    """Supported behavior is explicit; a framework label grants no capability."""

    adapter_ref: Reference
    framework: Literal["sdk_callable", "strands_tools", "langgraph_node"]
    framework_version: Version | None = None
    documentation_ref: str = Field(min_length=1, max_length=1024)
    supported_features: tuple[Literal["sync_call", "input_validation", "output_validation", "governed_boundary"], ...]
    unsupported_features: tuple[Literal["streaming", "checkpointing", "cancellation", "durable_replay", "direct_model", "direct_tool"], ...]
    required_packages: tuple[str, ...] = Field(default=(), max_length=8)
    conformance_profile_ref: Reference


class AssetCompatibility(ImmutableSchema):
    sdk_releases: tuple[Version, ...] = Field(min_length=1, max_length=32)
    contract_schema_refs: tuple[Reference, ...] = Field(min_length=1, max_length=32)
    runtime_refs: tuple[Reference, ...] = Field(min_length=1, max_length=32)
    orchestration_refs: tuple[Reference, ...] = Field(min_length=1, max_length=32)
    adapter_refs: tuple[Reference, ...] = Field(min_length=1, max_length=16)
    provider_refs: tuple[Reference, ...] = Field(default=(), max_length=32)


class TemplateParameter(ImmutableSchema):
    name: str = Field(pattern=r"^[a-z][a-z0-9_]{0,63}$")
    label: str = Field(min_length=1, max_length=128)
    description: str = Field(min_length=1, max_length=512)
    type: Literal["string", "integer", "boolean"]
    required: bool = True
    allowed_values: tuple[str | int | bool, ...] = Field(default=(), max_length=32)
    max_length: int = Field(default=256, ge=1, le=4096, strict=True)


class AssetManifest(ImmutableSchema):
    schema_version: Literal["aigp.registry.asset.v1"] = "aigp.registry.asset.v1"
    asset_ref: AssetRef
    version: Version
    kind: AssetKind
    display_name: str = Field(min_length=1, max_length=128)
    description: str = Field(min_length=1, max_length=1024)
    publisher_ref: Reference
    owner_ref: Reference
    license_ref: Reference
    support_ref: Reference
    release_notes: str = Field(min_length=1, max_length=2048)
    artifact: ArtifactDescriptor
    provenance: AssetProvenance
    compatibility: AssetCompatibility
    dependencies: tuple[AssetDependency, ...] = Field(default=(), max_length=32)
    required_capabilities: tuple[Reference, ...] = Field(min_length=1, max_length=32)
    required_binding_kinds: tuple[str, ...] = Field(min_length=1, max_length=32)
    permission_refs: tuple[Reference, ...] = Field(default=(), max_length=32)
    egress_refs: tuple[Reference, ...] = Field(default=(), max_length=32)
    required_gate_refs: tuple[Reference, ...] = Field(min_length=1, max_length=32)
    required_evidence_refs: tuple[Reference, ...] = Field(min_length=1, max_length=32)
    parameters: tuple[TemplateParameter, ...] = Field(default=(), max_length=32)
    output_schema: dict[str, JsonValue] = Field(default_factory=lambda: {"type": "object"})
    supersedes: AssetDependency | None = None

    @model_validator(mode="after")
    def exact_subjects(self):
        if self.provenance.subject_digest != self.artifact.digest:
            raise ValueError("Provenance subject must bind the exact artifact digest")
        keys = [(item.asset_ref, item.version) for item in self.dependencies]
        if len(keys) != len(set(keys)) or (self.asset_ref, self.version) in keys:
            raise ValueError("Dependencies must be unique and cannot refer to this version")
        names = [item.name for item in self.parameters]
        if len(names) != len(set(names)):
            raise ValueError("Parameter names must be unique")
        if self.supersedes and self.supersedes.asset_ref != self.asset_ref:
            raise ValueError("An upgrade must supersede a version of the same asset")
        return self


__all__ = [
    "AdapterFeatures", "ArtifactDescriptor", "AssetCompatibility", "AssetDependency",
    "AssetKind", "AssetLifecycle", "AssetManifest", "AssetProvenance", "TemplateParameter",
]
