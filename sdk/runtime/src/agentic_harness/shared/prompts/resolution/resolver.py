"""Resolve immutable prompts by explicit or active version."""

from __future__ import annotations

from collections.abc import Mapping

from agentic_harness.shared.contracts import SafeReference
from agentic_harness.shared.prompts.artifacts.hashing import content_hash
from agentic_harness.shared.prompts.artifacts.models import PromptArtifact
from agentic_harness.shared.prompts.composition.budgets import PromptBudgetPolicy
from agentic_harness.shared.prompts.evidence.events import PromptLifecycleEvent
from agentic_harness.shared.prompts.evidence.telemetry import (
    PromptLifecycleHook,
    emit_lifecycle,
    source_kind,
)
from agentic_harness.shared.prompts.governance.enforcement import PromptPolicyViolation
from agentic_harness.shared.prompts.integrations.caching import (
    MemoryPromptArtifactCache,
    PromptArtifactCache,
)
from agentic_harness.shared.prompts.resolution.bundles import PromptBundleProvider
from agentic_harness.shared.prompts.resolution.fallback import read_with_fallback
from agentic_harness.shared.prompts.resolution.precedence import select_prompt_version
from agentic_harness.shared.prompts.stores.protocol import PromptStore, PromptStoreError


class PromptResolver:
    """Resolve prompt artifacts from request bundles or versioned stores."""

    def __init__(
        self,
        primary: PromptStore,
        *,
        fallback: PromptStore | None = None,
        active_versions: Mapping[str, str] | None = None,
        lifecycle_hook: PromptLifecycleHook | None = None,
        quality_policy: PromptBudgetPolicy | None = None,
        artifact_cache: PromptArtifactCache | None = None,
        bundle_provider: PromptBundleProvider | None = None,
    ) -> None:
        self._primary = primary
        self._fallback = fallback
        self._active_versions = dict(active_versions or {})
        self._lifecycle_hook = lifecycle_hook
        self._quality_policy = quality_policy
        self._cache = artifact_cache if artifact_cache is not None else MemoryPromptArtifactCache()
        self._bundle_provider = bundle_provider

    @property
    def active_versions(self) -> dict[str, str]:
        """Return a copy of the configured active-version map."""

        return dict(self._active_versions)

    def resolve(
        self,
        name: str,
        version: str | None = None,
        *,
        references: tuple[SafeReference, ...] = (),
    ) -> PromptArtifact:
        """Resolve ``name`` to a request override or versioned store artifact."""

        if version is None and self._bundle_provider is not None:
            bundle_artifact = self._bundle_provider.resolve(name)
            if bundle_artifact is not None:
                self._enforce_quality(bundle_artifact, references=references)
                emit_lifecycle(
                    self._lifecycle_hook,
                    PromptLifecycleEvent.RESOLVE_COMPLETED,
                    name=name,
                    version=bundle_artifact.version,
                    outcome="succeeded",
                    source_kind=source_kind(bundle_artifact.source),
                    references=references,
                )
                return bundle_artifact

        selected_version = select_prompt_version(name, version, self._active_versions)
        cache_key = (name, selected_version)
        cached = self._cache.get(cache_key)
        if cached is not None:
            emit_lifecycle(
                self._lifecycle_hook,
                PromptLifecycleEvent.RESOLVE_COMPLETED,
                name=name,
                version=selected_version,
                outcome="succeeded",
                source_kind=source_kind(cached.source),
                cache_hit=True,
                references=references,
            )
            return cached

        rel_path = f"{name}/{selected_version}.md"
        try:
            result = read_with_fallback(self._primary, self._fallback, rel_path)
        except PromptStoreError:
            emit_lifecycle(
                self._lifecycle_hook,
                PromptLifecycleEvent.RESOLVE_FAILED,
                name=name,
                version=selected_version,
                outcome="failed",
                source_kind="fallback" if self._fallback is not None else "primary",
                fallback_used=self._fallback is not None,
                reason_code=(
                    "fallback_unavailable" if self._fallback is not None else "primary_unavailable"
                ),
                references=references,
            )
            raise

        artifact = PromptArtifact(
            name=name,
            version=selected_version,
            text=result.text,
            sha256=content_hash(result.text),
            source=result.source,
        )
        self._enforce_quality(artifact, references=references)
        self._cache.put(cache_key, artifact)
        emit_lifecycle(
            self._lifecycle_hook,
            PromptLifecycleEvent.RESOLVE_COMPLETED,
            name=name,
            version=selected_version,
            outcome="succeeded",
            source_kind=source_kind(result.source),
            fallback_used=result.fallback_used,
            references=references,
        )
        return artifact

    def get_text(
        self,
        name: str,
        version: str | None = None,
        *,
        references: tuple[SafeReference, ...] = (),
    ) -> str:
        """Return only the resolved prompt text."""

        return self.resolve(name, version, references=references).text

    def _enforce_quality(
        self,
        artifact: PromptArtifact,
        *,
        references: tuple[SafeReference, ...],
    ) -> None:
        if self._quality_policy is None:
            return
        try:
            self._quality_policy.enforce(artifact.text)
        except PromptPolicyViolation as exc:
            reason_code = (
                exc.analysis.findings[0].code
                if exc.analysis.findings
                else "quality_policy_violation"
            )
            emit_lifecycle(
                self._lifecycle_hook,
                PromptLifecycleEvent.QUALITY_CHECKED,
                name=artifact.name,
                version=artifact.version,
                outcome="failed",
                source_kind=source_kind(artifact.source),
                reason_code=reason_code,
                references=references,
            )
            raise
        emit_lifecycle(
            self._lifecycle_hook,
            PromptLifecycleEvent.QUALITY_CHECKED,
            name=artifact.name,
            version=artifact.version,
            outcome="succeeded",
            source_kind=source_kind(artifact.source),
            reason_code="quality_policy_compliant",
            references=references,
        )


__all__ = ["PromptResolver"]
