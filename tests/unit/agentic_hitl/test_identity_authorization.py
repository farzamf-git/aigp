from datetime import UTC, datetime

from agentic_harness.governance.hitl import ClaimCommand, ReviewSource, ReviewTask, claim


def test_review_claim_invokes_identity_authorization_hook():
    task = ReviewTask(
        review_id="review-1",
        tenant_id="tenant-1",
        subject_ref="application-1",
        authority_id="authority-1",
        authority_version=2,
        actor_binding_ref="reviewer-binding",
        source=ReviewSource.ASSESSMENT,
        category="exception",
        payload_ref="opaque://payload",
    )
    calls = []
    claim(
        task,
        ClaimCommand(
            reviewer_key="reviewer",
            reviewer_principal_ref="principal-ref",
            expected_version=0,
        ),
        now=datetime.now(UTC),
        authorize=lambda action, review, actor: calls.append((action, review.review_id, actor)),
    )
    assert calls == [("review:claim", "review-1", "principal-ref")]
