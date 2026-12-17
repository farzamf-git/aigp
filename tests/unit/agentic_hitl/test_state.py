from datetime import UTC, datetime, timedelta

import pytest

from agentic_harness.governance.hitl import (
    ClaimCommand,
    DecisionCommand,
    DecisionOutcome,
    ReviewConflict,
    ReviewLeaseDenied,
    ReviewSource,
    ReviewState,
    ReviewTask,
    claim,
    resolve,
)


def _task() -> ReviewTask:
    return ReviewTask(
        review_id="review-1",
        tenant_id="tenant-1",
        subject_ref="application-1",
        payload_version=2,
        source=ReviewSource.ASSESSMENT,
        category="BORDERLINE",
        payload_ref="application://application-1",
    )


def test_claim_and_resolve_require_versions_and_live_lease():
    now = datetime.now(UTC)
    claimed = claim(
        _task(),
        ClaimCommand(reviewer_key="human-1", expected_version=0, lease_seconds=60),
        now=now,
    )
    assert claimed.state == ReviewState.CLAIMED
    assert claimed.version == 1

    resolved = resolve(
        claimed,
        DecisionCommand(
            reviewer_key="human-1",
            outcome=DecisionOutcome.APPROVED,
            rationale_digest="a" * 64,
            expected_review_version=1,
            expected_payload_version=2,
            idempotency_key="decision-1",
            authorization_decision_id="authz-1",
        ),
        now=now + timedelta(seconds=1),
    )
    assert resolved.state == ReviewState.APPROVED
    assert resolved.version == 2
    assert resolved.decided_at is not None


def test_stale_version_and_expired_lease_fail_closed():
    now = datetime.now(UTC)
    with pytest.raises(ReviewConflict):
        claim(
            _task(),
            ClaimCommand(reviewer_key="human-1", expected_version=9),
            now=now,
        )


def test_vote_cannot_cross_payload_versions() -> None:
    now = datetime.now(UTC)
    claimed = claim(
        _task(),
        ClaimCommand(reviewer_key="human-1", expected_version=0, lease_seconds=60),
        now=now,
    )

    with pytest.raises(ReviewConflict, match="payload version changed"):
        resolve(
            claimed,
            DecisionCommand(
                reviewer_key="human-1",
                outcome=DecisionOutcome.APPROVED,
                rationale_digest="c" * 64,
                expected_review_version=claimed.version,
                expected_payload_version=3,
                idempotency_key="decision-stale-payload",
                authorization_decision_id="authz-stale-payload",
            ),
            now=now + timedelta(seconds=1),
        )

    claimed = claim(
        _task(),
        ClaimCommand(reviewer_key="human-1", expected_version=0, lease_seconds=30),
        now=now - timedelta(minutes=1),
    )
    with pytest.raises(ReviewLeaseDenied):
        resolve(
            claimed,
            DecisionCommand(
                reviewer_key="human-1",
                outcome=DecisionOutcome.DENIED,
                rationale_digest="b" * 64,
                expected_review_version=1,
                expected_payload_version=2,
                idempotency_key="decision-2",
                authorization_decision_id="authz-2",
            ),
            now=now,
        )
