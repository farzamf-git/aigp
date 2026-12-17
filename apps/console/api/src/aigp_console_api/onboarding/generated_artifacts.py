"""Fixed artifact names and templates; generation does not execute application code."""

from __future__ import annotations

from dataclasses import dataclass
from hashlib import sha256

from aigp_console_api.onboarding.canonical import CANONICALIZATION_VERSION, canonical_bytes
from aigp_console_api.onboarding.configuration_models import CompilationArtifact

GENERATOR_VERSION = "aigp-wiring-v1"


@dataclass(frozen=True)
class ApprovedWiringTemplate:
    """Injected from an approved source-bound adapter registry, never a request body."""
    template_ref: str
    source_subject_ref: str
    version: str
    expected_digest: str
    content: bytes

    def verified_bytes(self):
        if "sha256:" + sha256(self.content).hexdigest() != self.expected_digest:
            raise ValueError("Wiring template differs from its approved source-bound digest")
        if len(self.content) > 1024 * 1024:
            raise ValueError("Wiring template exceeds its approved limit")
        return bytes(self.content)


def generate_artifacts(*, settings, contracts, references, provenance, runtime_bindings, ci_requirements, source_map, subject, wiring_template=None):
    values = {
        "effective-configuration.json": {
            "schema_version": "aigp.compiled-configuration.v1", **subject, "settings": settings,
            "runtime_binding_plan": runtime_bindings,
            "secret_policies": references.get("secret_policies", ()),
        },
        "contracts.manifest.json": contracts,
        "resolved-references.json": references,
        "configuration-provenance.json": provenance,
        "runtime-binding-plan.json": runtime_bindings,
        "ci-requirements.json": ci_requirements,
        "aigp-source-map.json": {"generator_version": GENERATOR_VERSION, **source_map},
    }
    artifacts = {name: canonical_bytes(value) for name, value in values.items()}
    if wiring_template is not None:
        if wiring_template.source_subject_ref != subject["source_subject_ref"]:
            raise ValueError("Wiring template belongs to another approved application source")
        artifacts["generated/boundary_bindings.py"] = wiring_template.verified_bytes()
    manifest = {
        "schema_version": "aigp.generated-bundle.v1", "generator_version": GENERATOR_VERSION,
        "canonicalization_revision": CANONICALIZATION_VERSION,
        "subject": subject,
        "wiring_template_ref": wiring_template.template_ref if wiring_template else None,
        "files": [
            {"filename": name, "size_bytes": len(data), "digest": "sha256:" + sha256(data).hexdigest()}
            for name, data in sorted(artifacts.items())
        ],
    }
    artifacts["bundle.manifest.json"] = canonical_bytes(manifest)
    descriptors = tuple(CompilationArtifact(
        filename=name, media_type="text/x-python" if name.endswith(".py") else "application/json",
        digest="sha256:" + sha256(data).hexdigest(), size_bytes=len(data),
        artifact_ref="artifact:" + sha256(name.encode("utf-8") + b"\0" + data).hexdigest(),
    ) for name, data in sorted(artifacts.items()))
    return artifacts, descriptors
