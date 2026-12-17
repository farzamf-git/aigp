"""Console commands over Registry-owned assets and Delivery-owned generation."""
from __future__ import annotations

from typing import Literal

from pydantic import AwareDatetime, Field, JsonValue

from agentic_harness.control_plane.registry.marketplace import (
    AdapterFeatures,
    AssetLifecycle,
    AssetManifest,
)
from agentic_harness.shared.contracts import ImmutableSchema
from agentic_harness_delivery.development import (
    GeneratedBundle,
    GenerationSpec,
    TemplateDocument,
    TemplateFile,
)
from aigp_console_api.onboarding_contracts import ArtifactRef, Digest, ModelHeader, Reference


class AssetVerification(ModelHeader):
    manifest_digest: Digest
    artifact_digest: Digest
    signature_ref: Reference
    attestation_ref: Reference
    checks: tuple[Literal["signature", "provenance", "dependencies", "vulnerabilities", "license", "tests"], ...]
    evidence_refs: tuple[Reference, ...] = Field(min_length=1)
    expires_at: AwareDatetime
    validation_scope: Literal["controlled", "provider_verified"]


class CatalogueVersion(ModelHeader):
    manifest: AssetManifest
    manifest_digest: Digest
    state: AssetLifecycle = "draft"
    artifact: ArtifactRef
    verification: AssetVerification | None = None
    reviewed_by_ref: Reference | None = None
    reason: str | None = Field(default=None, max_length=1024)


class PublishAsset(ImmutableSchema):
    manifest: AssetManifest
    template: TemplateDocument


class AssetTransition(ImmutableSchema):
    state: Literal["submitted", "quarantined", "approved", "deprecated", "revoked"]
    reason: str = Field(min_length=1, max_length=1024)


class GenerateProject(ImmutableSchema):
    asset_version_ref: Reference
    project_name: str = Field(pattern=r"^[a-z][a-z0-9_]{0,62}$")
    system_ref: Reference
    adapter_ref: Reference
    parameters: dict[str, JsonValue] = Field(default_factory=dict)
    previous_generation_ref: Reference | None = None


class ProjectGeneration(ModelHeader):
    system_ref: Reference
    system_digest: Digest
    spec: GenerationSpec
    bundle: GeneratedBundle
    artifact: ArtifactRef
    edited_files: tuple[TemplateFile, ...] = ()
    edited_file_digests: dict[str, Digest] = Field(default_factory=dict)
    edited_digest: Digest | None = None
    source_revision: str | None = Field(default=None, max_length=256)
    source_digest: Digest | None = None
    previous_generation_ref: Reference | None = None


class EditProject(ImmutableSchema):
    files: tuple[TemplateFile, ...] = Field(min_length=1, max_length=256)


class BindProject(ImmutableSchema):
    source_revision: str = Field(min_length=1, max_length=256)
    source_digest: Digest


class GenerationSelection(ModelHeader):
    system_ref: Reference
    generation_ref: Reference


class CataloguePage(ImmutableSchema):
    items: tuple[CatalogueVersion, ...]
    next_cursor: str | None = None
    has_more: bool = False
    coverage: Literal["complete", "page"] = "complete"


class CatalogueArtifact(ImmutableSchema):
    artifact: ArtifactRef
    content: str = Field(max_length=1_048_576)


class DeveloperOptions(ImmutableSchema):
    adapters: tuple[AdapterFeatures, ...]
    systems: tuple[dict[str, str], ...]
    required_bindings: tuple[str, ...]
    verifier_configured: bool
    publishing_actor_ref: str
    template_drafts: tuple[PublishAsset, ...] = ()


class GenerationSummary(ImmutableSchema):
    ref: Reference
    scope_ref: Reference
    revision: int
    system_ref: Reference
    project_name: str
    bundle_digest: Digest
    edited_digest: Digest | None = None
    source_revision: str | None = None
    asset_lock: tuple[dict[str, str], ...]
    previous_generation_ref: Reference | None = None
    created_at: AwareDatetime


class UpgradePreview(ImmutableSchema):
    from_generation_ref: Reference
    to_asset_version_ref: Reference
    changed_fields: tuple[str, ...]
    permission_additions: tuple[str, ...]
    gate_additions: tuple[str, ...]
    egress_additions: tuple[str, ...]
    requires_generation_and_ci: Literal[True] = True
    affects_running_workloads: Literal[False] = False
