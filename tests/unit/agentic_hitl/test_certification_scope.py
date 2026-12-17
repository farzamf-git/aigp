"""Certification claim-boundary tests for reusable HITL evidence."""

import pytest

from agentic_harness.governance.hitl import HitlCertificationEvidence, HitlCertificationScope


def test_focused_hitl_evidence_cannot_claim_application_journey() -> None:
    evidence = HitlCertificationEvidence(
        scope=HitlCertificationScope.FOCUSED_BOUNDARY,
        synthetic_prerequisites=True,
        authorization_proven=True,
        atomic_decision_proven=True,
    )

    assert evidence.application_journey_proven is False


def test_focused_hitl_evidence_rejects_application_journey_claim() -> None:
    with pytest.raises(ValueError, match="focused boundary"):
        HitlCertificationEvidence(
            scope=HitlCertificationScope.FOCUSED_BOUNDARY,
            application_journey_proven=True,
        )


def test_full_hitl_journey_rejects_synthetic_prerequisites() -> None:
    with pytest.raises(ValueError, match="synthetic prerequisites"):
        HitlCertificationEvidence(
            scope=HitlCertificationScope.FULL_APPLICATION_JOURNEY,
            synthetic_prerequisites=True,
            application_journey_proven=True,
        )


def test_full_hitl_journey_requires_explicit_journey_proof() -> None:
    with pytest.raises(ValueError, match="causal references"):
        HitlCertificationEvidence(
            scope=HitlCertificationScope.FULL_APPLICATION_JOURNEY,
        )


def test_full_hitl_journey_requires_exact_review_bindings() -> None:
    with pytest.raises(ValueError, match="review subject"):
        HitlCertificationEvidence(
            scope=HitlCertificationScope.FULL_APPLICATION_JOURNEY,
            application_ref="application-1",
            workflow_ref="workflow-1",
            journey_ref="journey-1",
            review_ref="review-1",
            review_subject_ref="application-2",
            review_workflow_ref="workflow-1",
            decision_ref="decision-1",
            real_application_input_proven=True,
            review_requested_proven=True,
            authorization_proven=True,
            atomic_decision_proven=True,
            durable_release_proven=True,
            downstream_completion_proven=True,
            application_journey_proven=True,
        )


def test_full_hitl_journey_requires_every_lifecycle_proof() -> None:
    with pytest.raises(ValueError, match="durable_release_proven"):
        HitlCertificationEvidence(
            scope=HitlCertificationScope.FULL_APPLICATION_JOURNEY,
            application_ref="application-1",
            workflow_ref="workflow-1",
            journey_ref="journey-1",
            review_ref="review-1",
            review_subject_ref="application-1",
            review_workflow_ref="workflow-1",
            decision_ref="decision-1",
            real_application_input_proven=True,
            review_requested_proven=True,
            authorization_proven=True,
            atomic_decision_proven=True,
            downstream_completion_proven=True,
            application_journey_proven=True,
        )


def test_full_hitl_journey_accepts_one_complete_causal_envelope() -> None:
    evidence = HitlCertificationEvidence(
        scope=HitlCertificationScope.FULL_APPLICATION_JOURNEY,
        application_ref="application-1",
        workflow_ref="workflow-1",
        journey_ref="journey-1",
        review_ref="review-1",
        review_subject_ref="application-1",
        review_workflow_ref="workflow-1",
        decision_ref="decision-1",
        real_application_input_proven=True,
        review_requested_proven=True,
        authorization_proven=True,
        atomic_decision_proven=True,
        durable_release_proven=True,
        downstream_completion_proven=True,
        application_journey_proven=True,
    )

    assert evidence.scope is HitlCertificationScope.FULL_APPLICATION_JOURNEY
