"""Immutable, service-neutral evidence for a prepared deployment.

Receipts describe preparation; only the existing approval port grants authority.
References identify externally stored evidence, never credentials or raw reports.
"""

from __future__ import annotations

from typing import Annotated, Literal, Self

from pydantic import AwareDatetime, Field, StringConstraints, model_validator

from agentic_harness.shared.contracts import ImmutableSchema

type ReviewText = Annotated[
    str, StringConstraints(strip_whitespace=True, min_length=1, max_length=2048)
]
type ReviewDigest = Annotated[str, StringConstraints(pattern=r"^[a-f0-9]{64}$")]


class ReviewReference(ImmutableSchema):
    """Versioned evidence or artifact reference with a canonical SHA-256 digest."""

    ref: ReviewText
    digest: ReviewDigest


class DeploymentTarget(ImmutableSchema):
    """Provider scope and authenticated executor, without provider-native fields."""

    provider: ReviewText
    scope_ref: ReviewText
    environment: ReviewText
    regions: tuple[ReviewText, ...] = Field(min_length=1, max_length=32)
    principal_ref: ReviewText

    @model_validator(mode="after")
    def unique_regions(self) -> Self:
        if len(self.regions) != len(set(self.regions)):
            raise ValueError("target regions must be unique")
        return self


class ReadinessRequirement(ImmutableSchema):
    """Consumer-selected prerequisite; no universal service checklist."""

    check_id: ReviewText
    max_age_seconds: int = Field(gt=0, le=86400, strict=True)
    recheck_before_each_step: bool = Field(default=True, strict=True)


class ReadinessReport(ImmutableSchema):
    """Bounded result using the existing normalized control-outcome vocabulary."""

    check_id: ReviewText
    target: DeploymentTarget
    outcome: Literal["passed", "failed", "error", "skipped"]
    observed_at: AwareDatetime
    evidence: ReviewReference


class DeploymentReviewIntent(ImmutableSchema):
    """Policy and immutable release bindings declared before provider preparation."""

    release: ReviewReference
    target: DeploymentTarget
    verification: ReviewReference
    recovery: ReviewReference
    requirements: tuple[ReadinessRequirement, ...] = Field(default=(), max_length=128)
    allow_removals: bool = Field(default=False, strict=True)
    allow_replacements: bool = Field(default=False, strict=True)

    @model_validator(mode="after")
    def unique_checks(self) -> Self:
        ids = tuple(requirement.check_id for requirement in self.requirements)
        if len(ids) != len(set(ids)):
            raise ValueError("readiness requirement ids must be unique")
        return self


class PreviewEffect(ImmutableSchema):
    """Normalized provider effect; uncertainty belongs in explicit coverage gaps."""

    resource_ref: ReviewText
    action: Literal["add", "modify", "remove"]
    replacement: bool = Field(default=False, strict=True)


class ProviderPreview(ImmutableSchema):
    """Exact prepared operation, its inputs, baseline, and normalized effects."""

    step_id: ReviewText
    resource_id: ReviewText
    target: DeploymentTarget
    adapter_id: ReviewText
    inputs_digest: ReviewDigest
    execution_ref: ReviewText
    baseline: ReviewReference
    provider_evidence: ReviewReference
    observed_at: AwareDatetime
    effects: tuple[PreviewEffect, ...] = Field(default=(), max_length=4096)
    coverage_gaps: tuple[ReviewText, ...] = Field(default=(), max_length=128)
    no_changes: bool = Field(default=False, strict=True)

    @model_validator(mode="after")
    def unambiguous_effects(self) -> Self:
        refs = tuple(effect.resource_ref for effect in self.effects)
        if len(refs) != len(set(refs)):
            raise ValueError("preview effect references must be unique")
        if self.no_changes and self.effects:
            raise ValueError("a no-change preview cannot contain effects")
        return self


class DeploymentReviewReceipt(ImmutableSchema):
    """Persistable review evidence, deliberately containing no approval."""

    schema_version: Literal[1] = 1
    receipt_id: ReviewText
    intent_plan_digest: ReviewDigest
    application_id: ReviewText
    intent: DeploymentReviewIntent
    previews: tuple[ProviderPreview, ...] = Field(min_length=1, max_length=256)
    readiness: tuple[ReadinessReport, ...] = Field(default=(), max_length=128)
    created_at: AwareDatetime
    expires_at: AwareDatetime

    @model_validator(mode="after")
    def valid_shape(self) -> Self:
        if self.expires_at <= self.created_at:
            raise ValueError("receipt expiry must follow creation")
        steps = tuple(preview.step_id for preview in self.previews)
        if len(steps) != len(set(steps)):
            raise ValueError("receipt preview steps must be unique")
        checks = tuple(report.check_id for report in self.readiness)
        if len(checks) != len(set(checks)):
            raise ValueError("receipt readiness checks must be unique")
        return self


__all__ = [
    "DeploymentReviewIntent",
    "DeploymentReviewReceipt",
    "DeploymentTarget",
    "PreviewEffect",
    "ProviderPreview",
    "ReadinessReport",
    "ReadinessRequirement",
    "ReviewReference",
]
