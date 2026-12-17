"""Stages and promotion (plan WP EXE-4, gaps 55 and 8; race fixes D2, D3 and D8).

One kit digest runs through every stage of the resolved CD baseline in order (``dev`` → ``test``
→ ``prod`` at the hub; a spoke adds stages but never drops one, which CTL-2's contradiction
check enforces). Each stage after the first is a promotion: it binds the finished run of the
stage before (its execution ARN, the digest of its output and the facts-receipt digest), and a
promotion approved against one run is refused once that stage has re-run (D2). The approver is
never the preparer (:class:`~aigp_console_api.onboarding.hookup_flow.StageApproval`). A release
deploys every stage on the bundle version it was approved against (D8); a newer bundle only
stops it when the deterministic preflight against that bundle refuses the kit.
"""

from __future__ import annotations

import hashlib
import json

from pydantic import Field

from agentic_harness.shared.contracts import ImmutableSchema
from aigp_console_api.build_review import RuleStatus

_DIGEST = r"^sha256:[0-9a-f]{64}$"
SUCCEEDED = "SUCCEEDED"
BUNDLE_PIN_RULE = "hub:bundle_pin"  # the only rule a newer bundle is expected to fail (D8)


class PromotionRefused(RuntimeError):
    """The stage may not start: no evidence from the stage before, another digest, or a re-run."""


class StageEvidence(ImmutableSchema):
    """The finished run of one stage that the next stage's promotion binds (D2)."""

    stage: str = Field(min_length=1, max_length=64)
    kit_digest: str = Field(pattern=_DIGEST)
    execution_arn: str = Field(pattern=r"^arn:aws[a-z-]*:states:")
    evidence_digest: str = Field(pattern=_DIGEST)
    facts_digest: str = Field(pattern=_DIGEST)


def previous_stage(stages: tuple[str, ...], stage: str) -> str | None:
    """The stage a release must pass before ``stage``; ``None`` for the first one."""
    if stage not in stages:
        raise PromotionRefused(f"{stage} is not a stage of this release")
    index = stages.index(stage)
    return stages[index - 1] if index else None


def covers_cd_stages(kit_stages: tuple[str, ...], cd_stages: tuple[str, ...]) -> bool:
    """The kit lists every resolved CD stage in order; a release that skips one is refused."""
    remaining = iter(kit_stages)
    return all(stage in remaining for stage in cd_stages)


def stage_evidence(*, stage: str, kit_digest: str, execution_arn: str, status: str,
                   output: str | None) -> StageEvidence | None:
    """Evidence of a finished run from ``DescribeExecution``; anything but a success is no evidence."""
    if status != SUCCEEDED or not output:
        return None
    facts = json.loads(output).get("receipt_digest")  # the read-back step's signed facts receipt
    if not isinstance(facts, str):
        return None
    return StageEvidence(stage=stage, kit_digest=kit_digest, execution_arn=execution_arn,
                         evidence_digest="sha256:" + hashlib.sha256(output.encode()).hexdigest(), facts_digest=facts)


def require_promotion(*, stages: tuple[str, ...], stage: str, kit_digest: str,
                      latest_previous: StageEvidence | None,
                      bound: StageEvidence | None = None) -> StageEvidence | None:
    """Return the evidence this stage binds, or refuse. ``bound`` is what the promotion was prepared against."""
    before = previous_stage(stages, stage)
    if before is None:
        return None
    if latest_previous is None or latest_previous.stage != before:
        raise PromotionRefused(f"{stage} needs a succeeded {before} run with evidence first")
    if latest_previous.kit_digest != kit_digest:
        raise PromotionRefused(f"the last {before} run deployed another kit digest; every stage runs the same digest")
    if bound is not None and bound != latest_previous:
        raise PromotionRefused(f"{before} re-ran after this promotion was prepared; prepare a new attempt")
    return latest_previous


def new_bundle_failures(results) -> tuple[str, ...]:
    """D8: the blocking preflight failures against a newer bundle, ignoring that the kit pins the old one."""
    return tuple(f"{item.rule_id}: {item.reason}" for item in results
                 if item.blocking and item.status is not RuleStatus.MET and item.rule_id != BUNDLE_PIN_RULE)


__all__ = [
    "PromotionRefused",
    "StageEvidence",
    "covers_cd_stages",
    "new_bundle_failures",
    "previous_stage",
    "require_promotion",
    "stage_evidence",
]
