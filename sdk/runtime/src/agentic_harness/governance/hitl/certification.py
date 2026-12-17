"""Reusable scope contracts for HITL provider-live certification."""

from __future__ import annotations

from enum import StrEnum
from typing import Literal

from pydantic import Field, model_validator

from agentic_harness.shared.contracts import ImmutableSchema


class HitlCertificationScope(StrEnum):
    """The claim a HITL canary is permitted to make."""

    FOCUSED_BOUNDARY = "focused_boundary"
    FULL_APPLICATION_JOURNEY = "full_application_journey"


class HitlCertificationEvidence(ImmutableSchema):
    """One indivisible HITL certification claim and its causal bindings."""

    scope: HitlCertificationScope
    synthetic_prerequisites: bool = False
    application_ref: str | None = Field(default=None, min_length=1, max_length=256)
    workflow_ref: str | None = Field(default=None, min_length=1, max_length=256)
    journey_ref: str | None = Field(default=None, min_length=1, max_length=256)
    review_ref: str | None = Field(default=None, min_length=1, max_length=256)
    review_subject_ref: str | None = Field(default=None, min_length=1, max_length=256)
    review_workflow_ref: str | None = Field(default=None, min_length=1, max_length=256)
    decision_ref: str | None = Field(default=None, min_length=1, max_length=256)
    real_application_input_proven: bool | None = None
    review_requested_proven: bool | None = None
    authorization_proven: bool = False
    atomic_decision_proven: bool = False
    durable_release_proven: bool = False
    downstream_completion_proven: bool | None = None
    application_journey_proven: bool = False

    @model_validator(mode="after")
    def _prevent_overclaiming(self) -> HitlCertificationEvidence:
        if (
            self.scope is HitlCertificationScope.FOCUSED_BOUNDARY
            and self.application_journey_proven
        ):
            raise ValueError("focused boundary evidence cannot claim an application journey")
        if (
            self.scope is HitlCertificationScope.FULL_APPLICATION_JOURNEY
            and self.synthetic_prerequisites
        ):
            raise ValueError("full application journey evidence cannot use synthetic prerequisites")
        if self.scope is HitlCertificationScope.FULL_APPLICATION_JOURNEY:
            causal_refs = {
                "application_ref": self.application_ref,
                "workflow_ref": self.workflow_ref,
                "journey_ref": self.journey_ref,
                "review_ref": self.review_ref,
                "review_subject_ref": self.review_subject_ref,
                "review_workflow_ref": self.review_workflow_ref,
                "decision_ref": self.decision_ref,
            }
            missing_refs = tuple(name for name, value in causal_refs.items() if not value)
            if missing_refs:
                raise ValueError(
                    "full application journey evidence is missing causal references: "
                    + ", ".join(missing_refs)
                )
            if self.review_subject_ref != self.application_ref:
                raise ValueError("review subject must match the certified application")
            if self.review_workflow_ref != self.workflow_ref:
                raise ValueError("review workflow must match the certified workflow")
            required_proofs = {
                "real_application_input_proven": self.real_application_input_proven,
                "review_requested_proven": self.review_requested_proven,
                "authorization_proven": self.authorization_proven,
                "atomic_decision_proven": self.atomic_decision_proven,
                "durable_release_proven": self.durable_release_proven,
                "downstream_completion_proven": self.downstream_completion_proven,
                "application_journey_proven": self.application_journey_proven,
            }
            missing_proofs = tuple(name for name, proven in required_proofs.items() if not proven)
            if missing_proofs:
                raise ValueError(
                    "full application journey evidence is missing required proof: "
                    + ", ".join(missing_proofs)
                )
        return self


class HitlApplicationProgressEvidence(ImmutableSchema):
    """Honest partial proof that a real application reached HITL escalation."""

    scope: Literal["application_escalation"] = "application_escalation"
    scenario: Literal["escalated"] = "escalated"
    workflow_ref: str = Field(min_length=1, max_length=256)
    journey_ref: str = Field(min_length=1, max_length=256)
    expected_outcome: Literal["ESCALATED"] = "ESCALATED"
    observed_outcome: Literal["ESCALATED"] = "ESCALATED"
    real_application_input_proven: Literal[True] = True
    durable_checkpoint_proven: bool
    application_journey_proven: Literal[False] = False


__all__ = [
    "HitlApplicationProgressEvidence",
    "HitlCertificationEvidence",
    "HitlCertificationScope",
]
