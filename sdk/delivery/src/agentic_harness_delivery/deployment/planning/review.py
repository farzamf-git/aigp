"""Pure review binding and freshness validation; no provider access."""

from __future__ import annotations

import hashlib
import json
from dataclasses import replace
from datetime import UTC, datetime
from typing import Any

from agentic_harness_delivery.deployment.console import StepError
from agentic_harness_delivery.deployment.contracts import DeploymentPlan, LifecycleAction
from agentic_harness_delivery.deployment.contracts.json_values import thaw_json
from agentic_harness_delivery.deployment.contracts.review import (
    DeploymentReviewIntent,
    DeploymentReviewReceipt,
    ProviderPreview,
    ReadinessReport,
    ReadinessRequirement,
)
from agentic_harness_delivery.deployment.planning.digest import plan_digest

REVIEW_INTENT_KEY = "deployment_review_intent"
REVIEW_BINDING_KEY = "deployment_review"
INPUTS_DIGEST_KEY = "deployment_inputs_digest"


def review_digest(payload: Any) -> str:
    """Canonical JSON SHA-256; reject non-finite and arbitrary Python values."""
    return hashlib.sha256(
        json.dumps(payload, sort_keys=True, separators=(",", ":"), allow_nan=False).encode()
    ).hexdigest()


def bind_review_intent(plan: DeploymentPlan, intent: DeploymentReviewIntent) -> DeploymentPlan:
    """Declare release/target/policy before computing the immutable intent digest."""
    if REVIEW_BINDING_KEY in plan.metadata or REVIEW_INTENT_KEY in plan.metadata:
        raise ValueError("plan already contains reserved review metadata")
    return replace(
        plan, metadata={**plan.metadata, REVIEW_INTENT_KEY: intent.model_dump(mode="json")}
    )


def preview_digest(preview: ProviderPreview) -> str:
    """Compare material provider facts while allowing a later observation time."""
    return review_digest(preview.model_dump(mode="json", exclude={"observed_at"}))


def validate_readiness(
    requirement: ReadinessRequirement,
    report: ReadinessReport,
    intent: DeploymentReviewIntent,
    *,
    now: datetime,
) -> None:
    _aware(now)
    age = (now - report.observed_at).total_seconds()
    if (
        report.check_id != requirement.check_id
        or report.target != intent.target
        or report.outcome != "passed"
        or age < 0
        or age >= requirement.max_age_seconds
    ):
        _reject("readiness evidence is missing, unsuccessful, stale, or for another target")


def validate_receipt(
    intent_plan: DeploymentPlan, receipt: DeploymentReviewReceipt, *, now: datetime
) -> None:
    """Prove receipt scope and coverage against P0, independently of its producer."""
    _aware(now)
    if REVIEW_BINDING_KEY in intent_plan.metadata:
        _reject("intent plan already contains a review binding")
    try:
        intent = DeploymentReviewIntent.model_validate(
            thaw_json(intent_plan.metadata[REVIEW_INTENT_KEY])
        )
    except (KeyError, ValueError, TypeError) as exc:
        raise StepError("plan has no valid review intent", "declare review intent first") from exc
    if (
        receipt.intent_plan_digest != plan_digest(intent_plan)
        or receipt.application_id != intent_plan.application_id
        or receipt.intent != intent
        or not receipt.created_at <= now < receipt.expires_at
    ):
        _reject("receipt does not bind the current intent, application, or validity period")
    if tuple(preview.step_id for preview in receipt.previews) != tuple(
        step.step_id for step in intent_plan.steps
    ):
        _reject("receipt must cover every plan step in exact order")
    for step, preview in zip(intent_plan.steps, receipt.previews, strict=True):
        if (
            step.action is not LifecycleAction.DEPLOY
            or preview.resource_id != step.resource.resource_id
            or preview.target != intent.target
            or step.resource.region not in intent.target.regions
            or preview.inputs_digest != step.resource.metadata.get(INPUTS_DIGEST_KEY)
            or preview.observed_at > receipt.created_at
            or preview.coverage_gaps
        ):
            _reject("provider preview has incomplete coverage or mismatched inputs/target")
        if (
            any(effect.action == "remove" for effect in preview.effects)
            and not intent.allow_removals
        ):
            _reject("resource removals are not declared in review intent")
        if any(effect.replacement for effect in preview.effects) and not intent.allow_replacements:
            _reject("resource replacements are not declared in review intent")
    if tuple(report.check_id for report in receipt.readiness) != tuple(
        requirement.check_id for requirement in intent.requirements
    ):
        _reject("receipt must contain exactly the declared readiness checks")
    for requirement, report in zip(intent.requirements, receipt.readiness, strict=True):
        if report.observed_at > receipt.created_at:
            _reject("readiness evidence was observed after receipt creation")
        # Volatile reports are reobserved before execution; the historical
        # receipt proves they passed during preparation, not that they stay fresh.
        validate_readiness(requirement, report, intent, now=receipt.created_at)
        if not requirement.recheck_before_each_step:
            validate_readiness(requirement, report, intent, now=now)


def bind_review_receipt(
    intent_plan: DeploymentPlan, receipt: DeploymentReviewReceipt, *, now: datetime
) -> DeploymentPlan:
    """P1 is P0 plus one reserved binding; receipt never contains the P1 digest."""
    validate_receipt(intent_plan, receipt, now=now)
    binding = {
        "intent_plan_digest": receipt.intent_plan_digest,
        "receipt_id": receipt.receipt_id,
        "receipt_digest": review_digest(receipt.model_dump(mode="json")),
    }
    return replace(intent_plan, metadata={**intent_plan.metadata, REVIEW_BINDING_KEY: binding})


def validate_reviewed_plan(
    plan: DeploymentPlan, receipt: DeploymentReviewReceipt, *, now: datetime
) -> None:
    """Independently recover P0 and prove P1 and its receipt have not changed."""
    binding = plan.metadata.get(REVIEW_BINDING_KEY)
    expected = {
        "intent_plan_digest": receipt.intent_plan_digest,
        "receipt_id": receipt.receipt_id,
        "receipt_digest": review_digest(receipt.model_dump(mode="json")),
    }
    if binding is None or thaw_json(binding) != expected:
        _reject("reviewed plan has a missing or changed receipt binding")
    intent_plan = replace(
        plan,
        metadata={key: value for key, value in plan.metadata.items() if key != REVIEW_BINDING_KEY},
    )
    validate_receipt(intent_plan, receipt, now=now)


def _aware(now: datetime) -> None:
    if now.tzinfo is None or now.utcoffset() != UTC.utcoffset(now):
        raise ValueError("review clock must return a UTC-aware timestamp")


def _reject(message: str) -> None:
    raise StepError(message, "prepare a new review and obtain approval for its exact plan digest")


__all__ = [
    "INPUTS_DIGEST_KEY",
    "REVIEW_BINDING_KEY",
    "REVIEW_INTENT_KEY",
    "bind_review_intent",
    "bind_review_receipt",
    "preview_digest",
    "review_digest",
    "validate_readiness",
    "validate_receipt",
    "validate_reviewed_plan",
]
