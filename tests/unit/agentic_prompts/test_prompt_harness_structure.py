"""Ownership boundaries and compatibility tests for the Prompt capability."""

from __future__ import annotations

import pytest
from pydantic import ValidationError

from agentic_harness.shared.config.features import BasePromptGovernanceConfig as LegacyPromptConfig
from agentic_harness.shared.prompts import (
    AgentCoreConfigBundleProvider,
    BasePromptGovernanceConfig,
    MemoryPromptArtifactCache,
    MemoryPromptStore,
    PromptActivationStore,
    PromptArtifact,
    PromptConfig,
    PromptEvaluationGate,
    PromptPublisher,
    PromptResolver,
    PromptSection,
    PromptVersionRecord,
    PromptVersionState,
)
from agentic_harness.shared.prompts.artifacts import PromptArtifact as CanonicalArtifact
from agentic_harness.shared.prompts.artifacts import PromptSection as CanonicalSection
from agentic_harness.shared.prompts.composer import PromptResolver as LegacyResolver
from agentic_harness.shared.prompts.models import PromptArtifact as LegacyArtifact
from agentic_harness.shared.prompts.models import PromptSection as LegacySection
from agentic_harness.shared.prompts.resolution import PromptResolver as CanonicalResolver


def test_package_root_and_flat_modules_preserve_existing_types() -> None:
    assert PromptArtifact is CanonicalArtifact is LegacyArtifact
    assert PromptSection is CanonicalSection is LegacySection
    assert PromptResolver is CanonicalResolver is LegacyResolver


def test_owner_local_prompt_config_preserves_legacy_shape_and_validation() -> None:
    assert PromptConfig is BasePromptGovernanceConfig
    assert BasePromptGovernanceConfig().model_dump() == LegacyPromptConfig().model_dump()

    with pytest.raises(ValidationError, match="prompt bucket is required"):
        BasePromptGovernanceConfig(backend="s3")

    configured = BasePromptGovernanceConfig(
        backend="s3",
        bucket="versioned-prompts",
        prefix="managed/prompts",
    )
    assert configured.bucket == "versioned-prompts"


def test_resolver_uses_extracted_store_and_cache_ports() -> None:
    store = MemoryPromptStore({"quality/v1.md": "Return a structured result."})
    cache = MemoryPromptArtifactCache()
    resolver = PromptResolver(
        store,
        active_versions={"quality": "v1"},
        artifact_cache=cache,
    )

    first = resolver.resolve("quality")
    second = resolver.resolve("quality")

    assert first is second
    assert cache.get(("quality", "v1")) is first
    assert first.source == "memory:quality/v1.md"


def test_agentcore_bundle_adapter_is_optional_and_fail_open() -> None:
    provider = AgentCoreConfigBundleProvider(
        lambda: {
            "prompts": {
                "quality": {
                    "text": "Optimized quality prompt.",
                    "version": "candidate-2",
                }
            }
        },
        reference_loader=lambda: "bundle/example@2",
    )
    resolver = PromptResolver(
        MemoryPromptStore({"quality/v1.md": "Stable quality prompt."}),
        active_versions={"quality": "v1"},
        bundle_provider=provider,
    )

    candidate = resolver.resolve("quality")
    stable = resolver.resolve("quality", "v1")

    assert candidate.version == "candidate-2"
    assert candidate.source == "agentcore-config-bundle:bundle/example@2"
    assert stable.text == "Stable quality prompt."

    unavailable = AgentCoreConfigBundleProvider(lambda: (_ for _ in ()).throw(RuntimeError()))
    fallback_resolver = PromptResolver(
        MemoryPromptStore({"quality/v1.md": "Stable quality prompt."}),
        active_versions={"quality": "v1"},
        bundle_provider=unavailable,
    )
    assert fallback_resolver.resolve("quality").version == "v1"


def test_lifecycle_and_evaluation_boundaries_are_structural_ports() -> None:
    artifact = PromptArtifact(
        name="quality",
        version="v2",
        text="Return a structured result.",
        sha256="a" * 64,
        source="memory:quality/v2.md",
    )

    class _Publisher:
        def publish(self, candidate: PromptArtifact) -> PromptVersionRecord:
            return PromptVersionRecord(
                prompt=candidate.reference(),
                state=PromptVersionState.PUBLISHED,
            )

    class _Activation:
        def active_version(self, name: str) -> str | None:
            return "v1" if name == "quality" else None

        def activate(self, name: str, version: str) -> PromptVersionRecord:
            return PromptVersionRecord(
                prompt=artifact.reference().model_copy(update={"name": name, "version": version}),
                state=PromptVersionState.ACTIVE,
            )

    class _Evaluation:
        def approve(
            self,
            candidate: PromptArtifact,
            *,
            active: PromptArtifact | None = None,
        ) -> bool:
            return candidate.sha256 != (active.sha256 if active else None)

    publisher = _Publisher()
    activation = _Activation()
    evaluation = _Evaluation()

    assert isinstance(publisher, PromptPublisher)
    assert isinstance(activation, PromptActivationStore)
    assert isinstance(evaluation, PromptEvaluationGate)
    assert publisher.publish(artifact).state is PromptVersionState.PUBLISHED
    assert evaluation.approve(artifact) is True
