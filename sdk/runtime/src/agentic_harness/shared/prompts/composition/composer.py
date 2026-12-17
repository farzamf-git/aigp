"""Compose immutable prompt artifacts from ordered sections."""

from __future__ import annotations

from agentic_harness.shared.contracts import SafeReference
from agentic_harness.shared.prompts.artifacts.hashing import content_hash
from agentic_harness.shared.prompts.artifacts.models import PromptArtifact
from agentic_harness.shared.prompts.artifacts.sections import PromptSection
from agentic_harness.shared.prompts.composition.budgets import PromptBudgetPolicy
from agentic_harness.shared.prompts.composition.ordering import (
    DeclaredSectionOrder,
    PromptSectionOrder,
)
from agentic_harness.shared.prompts.evidence.events import PromptLifecycleEvent
from agentic_harness.shared.prompts.evidence.telemetry import (
    PromptLifecycleHook,
    emit_lifecycle,
)
from agentic_harness.shared.prompts.governance.enforcement import PromptPolicyViolation


def compose(
    name: str,
    sections: list[PromptSection],
    *,
    version: str = "v1",
    separator: str = "\n\n",
    lifecycle_hook: PromptLifecycleHook | None = None,
    references: tuple[SafeReference, ...] = (),
    quality_policy: PromptBudgetPolicy | None = None,
    section_order: PromptSectionOrder | None = None,
) -> PromptArtifact:
    """Compose ordered sections, enforce policy, and record their manifest."""

    ordered = (section_order or DeclaredSectionOrder()).order(sections)
    text = separator.join(section.text for section in ordered)
    _enforce_quality(
        quality_policy,
        text,
        sections=ordered,
        lifecycle_hook=lifecycle_hook,
        name=name,
        version=version,
        references=references,
    )
    artifact = PromptArtifact(
        name=name,
        version=version,
        text=text,
        sha256=content_hash(text),
        source="composed",
        sections=tuple(section.reference() for section in ordered),
    )
    emit_lifecycle(
        lifecycle_hook,
        PromptLifecycleEvent.COMPOSED,
        name=name,
        version=version,
        outcome="succeeded",
        source_kind="composed",
        section_count=len(ordered),
        references=references,
    )
    return artifact


def _enforce_quality(
    policy: PromptBudgetPolicy | None,
    text: str,
    *,
    sections: tuple[PromptSection, ...],
    lifecycle_hook: PromptLifecycleHook | None,
    name: str,
    version: str,
    references: tuple[SafeReference, ...],
) -> None:
    if policy is None:
        return
    try:
        policy.enforce(text, sections=sections)
    except PromptPolicyViolation as exc:
        reason_code = (
            exc.analysis.findings[0].code if exc.analysis.findings else "quality_policy_violation"
        )
        emit_lifecycle(
            lifecycle_hook,
            PromptLifecycleEvent.QUALITY_CHECKED,
            name=name,
            version=version,
            outcome="failed",
            source_kind="composed",
            section_count=len(sections),
            reason_code=reason_code,
            references=references,
        )
        raise
    emit_lifecycle(
        lifecycle_hook,
        PromptLifecycleEvent.QUALITY_CHECKED,
        name=name,
        version=version,
        outcome="succeeded",
        source_kind="composed",
        section_count=len(sections),
        reason_code="quality_policy_compliant",
        references=references,
    )


__all__ = ["compose"]
