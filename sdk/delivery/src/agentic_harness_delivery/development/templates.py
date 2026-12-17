"""Two generic publisher inputs, deliberately unapproved until normal review.

These examples are portable application skeletons, not business implementations,
deployment receipts or provider conformance claims.
"""
from agentic_harness.control_plane.registry.marketplace import (
    ArtifactDescriptor,
    AssetCompatibility,
    AssetManifest,
    AssetProvenance,
)

from .generator import TemplateDocument, TemplateFile, canonical, digest


def generic_templates(*, publisher_ref, owner_ref, sdk_release, runtime_ref, orchestration_ref, gate_ref):
    common = dict(
        publisher_ref=publisher_ref, owner_ref=owner_ref, license_ref="license:Apache-2.0",
        support_ref="support:application-owner", version="1.0.0",
        compatibility=AssetCompatibility(sdk_releases=(sdk_release,),
            contract_schema_refs=("schema:aigp.development.request.v1",),
            runtime_refs=(runtime_ref,), orchestration_refs=(orchestration_ref,),
            adapter_refs=("adapter:aigp-callable@1", "adapter:strands-tools@1", "adapter:langgraph-node@1")),
        required_capabilities=("capability:contracts", "capability:identity", "capability:gateway",
                               "capability:registry", "capability:policy", "capability:finops", "capability:observability"),
        required_binding_kinds=("identity", "gateway", "registry", "policy", "contracts", "configuration", "observability", "finops"),
        required_gate_refs=(gate_ref,), required_evidence_refs=("evidence:governed-call-conformance",),
    )
    result = []
    for name, kind, description, content in (
        ("request-service", "project_template", "A typed request/response service using an application-supplied governed boundary.",
         "# Request service\n\nImplement the application-owned request boundary and evaluate contract failures, denied identity, route and budget limits. No model/provider call is supplied.\n"),
        ("review-workflow", "workflow", "A typed workflow with explicit human-review and durable-binding requirements.",
         "# Review workflow\n\nSelect approved orchestration, human-review and durable bindings through their owners. Keep activity side effects idempotent. This template does not create a namespace, worker or human approval.\n"),
    ):
        template = TemplateDocument(files=(TemplateFile(path="GUIDE.md", content=content),))
        raw = canonical(template.model_dump(mode="json"))
        artifact = ArtifactDescriptor(artifact_ref=f"artifact:aigp-{name}@1.0.0", digest=digest(raw), size_bytes=len(raw))
        manifest = AssetManifest(asset_ref=f"asset:aigp-{name}", kind=kind, display_name=name.replace("-", " ").title(),
            description=description, release_notes="Initial generic application-owned skeleton.",
            artifact=artifact, provenance=AssetProvenance(source_repository_ref="repository:aigp-blueprints",
                source_revision="publisher-must-bind-an-exact-source-revision", builder_ref="builder:aigp-static-json",
                signature_ref=f"signature:publisher-required-{name}", attestation_ref=f"attestation:publisher-required-{name}",
                subject_digest=artifact.digest), **common)
        result.append((manifest, template))
    return tuple(result)
