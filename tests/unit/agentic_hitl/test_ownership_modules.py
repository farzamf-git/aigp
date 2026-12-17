from datetime import UTC, datetime, timedelta

import pytest

from agentic_harness.governance.hitl.contracts import (
    ClaimCommand,
    DecisionCommand,
    DecisionOutcome,
    ReviewEvent,
    ReviewQueueQuery,
    ReviewSource,
    ReviewState,
    ReviewTask,
)
from agentic_harness.governance.hitl.decisions import (
    command_fingerprint,
    prepare_decision,
    prepare_event,
    prepare_transition,
)
from agentic_harness.governance.hitl.lifecycle import (
    ReviewConflict,
    ReviewCursorExpired,
    claim,
    reopen,
    resolve,
)
from agentic_harness.governance.hitl.queueing import normalize_queue_query, review_queue_sort_key
from agentic_harness.governance.hitl.streaming import (
    StreamReauthorizationPlan,
    heartbeat_frame,
    parse_last_event_id,
    reconnect_frame,
    review_event_frame,
    terminal_error_frame,
)


def _task(*, review_id: str = "review-1", priority: int = 50) -> ReviewTask:
    return ReviewTask(
        review_id=review_id,
        tenant_id="tenant-1",
        subject_ref="application-1",
        payload_version=2,
        source=ReviewSource.ASSESSMENT,
        category="BORDERLINE",
        payload_ref="application://application-1",
        priority=priority,
    )


def _command(*, authorization_decision_id: str = "authz-1") -> DecisionCommand:
    return DecisionCommand(
        reviewer_key="reviewer-1",
        reviewer_principal_ref="ref_principal",
        authentication_context_ref="ref_authentication",
        outcome=DecisionOutcome.APPROVED,
        rationale_digest="a" * 64,
        expected_review_version=1,
        expected_payload_version=2,
        idempotency_key="decision-1",
        authorization_decision_id=authorization_decision_id,
    )


def test_atomic_plans_allocate_ordered_events_without_repository_reads():
    now = datetime.now(UTC)
    task = _task()
    claimed = claim(
        task,
        ClaimCommand(reviewer_key="reviewer-1", expected_version=0, lease_seconds=60),
        now=now,
    )
    transition = prepare_transition(
        task,
        claimed,
        event_type="review.claimed",
        actor_key="reviewer-1",
    )
    decision = prepare_decision(claimed, _command(), now=now + timedelta(seconds=1))
    completed = prepare_event(
        decision.task,
        "review.release_completed",
        sequence=decision.event.sequence + 1,
    )

    assert [transition.event.sequence, decision.event.sequence, completed.sequence] == [2, 3, 4]
    assert decision.decision.reviewer_principal_ref == "ref_principal"
    assert decision.task.assigned_reviewer_key is None
    assert decision.task.lease_expires_at is None


def test_atomic_plans_are_stable_for_an_idempotent_retry():
    now = datetime.now(UTC)
    task = claim(
        _task(),
        ClaimCommand(reviewer_key="reviewer-1", expected_version=0, lease_seconds=60),
        now=now,
    )

    first = prepare_decision(task, _command(), now=now + timedelta(seconds=1))
    retried = prepare_decision(task, _command(), now=now + timedelta(seconds=1))

    assert first.transaction_token == retried.transaction_token
    assert first.decision.decision_id == retried.decision.decision_id
    assert first.event.event_id == retried.event.event_id
    assert first.event.occurred_at == retried.event.occurred_at


def test_terminal_records_from_the_previous_schema_clear_stale_leases_on_read():
    now = datetime.now(UTC)

    task = ReviewTask.model_validate(
        {
            **_task().model_dump(),
            "state": ReviewState.APPROVED,
            "assigned_reviewer_key": "legacy-reviewer",
            "lease_expires_at": now + timedelta(minutes=5),
            "decided_at": now,
            "approval_votes": 1,
        }
    )

    assert task.assigned_reviewer_key is None
    assert task.lease_expires_at is None


def test_reusable_contract_does_not_fabricate_legacy_quorum_evidence():
    now = datetime.now(UTC)

    with pytest.raises(ValueError, match="approval quorum"):
        ReviewTask.model_validate(
            {
                **_task().model_dump(),
                "state": ReviewState.APPROVED,
                "decided_at": now,
                "approval_votes": 0,
            }
        )


def test_idempotency_fingerprint_ignores_fresh_authorization_evidence_only():
    first = _command(authorization_decision_id="authz-1")
    retried = _command(authorization_decision_id="authz-2")
    changed_identity = retried.model_copy(update={"reviewer_principal_ref": "ref_other"})

    assert command_fingerprint(first) == command_fingerprint(retried)
    assert command_fingerprint(first) != command_fingerprint(changed_identity)


def test_queue_query_is_clamped_and_order_is_priority_then_due_time():
    query = normalize_queue_query(
        ReviewQueueQuery(tenant_id="tenant-1", limit=100),
        maximum_page_size=25,
    )
    urgent = _task(review_id="urgent", priority=90)
    normal = _task(review_id="normal", priority=50)

    assert query.limit == 25
    assert sorted([normal, urgent], key=review_queue_sort_key) == [urgent, normal]


def test_claim_and_resolve_reject_a_past_due_review():
    now = datetime.now(UTC)
    due = _task().model_copy(update={"due_at": now - timedelta(seconds=1)})
    with pytest.raises(ReviewConflict, match="deadline"):
        claim(
            due,
            ClaimCommand(reviewer_key="reviewer-1", expected_version=0, lease_seconds=60),
            now=now,
        )

    claimed = due.model_copy(
        update={
            "due_at": now - timedelta(seconds=1),
            "state": ReviewState.CLAIMED,
            "assigned_reviewer_key": "reviewer-1",
            "lease_expires_at": now + timedelta(minutes=1),
            "version": 1,
        }
    )
    with pytest.raises(ReviewConflict, match="deadline"):
        resolve(claimed, _command(), now=now)


def test_sse_helpers_reject_invalid_cursors_and_emit_bounded_frames():
    event = ReviewEvent(
        event_id="event-1",
        review_id="review-1",
        sequence=3,
        event_type="review.decided\nignored",
        state=ReviewState.APPROVED,
    )

    assert parse_last_event_id("3") == 3
    with pytest.raises(ReviewCursorExpired):
        parse_last_event_id("-1")
    frame = review_event_frame(event)
    assert frame.startswith("id: 3\nevent: review.decidedignored\n")
    assert '"review_id":"review-1"' in frame
    assert heartbeat_frame() == ": keepalive\n\n"


def test_stream_reauthorization_is_bounded_by_configuration():
    plan = StreamReauthorizationPlan(
        heartbeat_seconds=5,
        connection_seconds=20,
        reconnect_milliseconds=750,
    )

    assert plan.loops_per_connection == 4
    assert plan.loops_per_authorization == 4
    assert plan.is_due(3) is False
    assert plan.is_due(4) is True
    assert reconnect_frame(750) == "retry: 750\nevent: reconnect\ndata: {}\n\n"

    now = datetime.now(UTC)
    assert plan.authorization_deadline(
        expires_at=now + timedelta(minutes=10),
        authenticated_at=now - timedelta(minutes=4),
        max_auth_age_seconds=300,
    ) == now + timedelta(minutes=1)


def test_stream_policy_is_independent_of_provider_timeout_and_errors_are_bounded():
    plan = StreamReauthorizationPlan(
        heartbeat_seconds=15,
        connection_seconds=45,
        reconnect_milliseconds=1250,
    )

    assert plan.loops_per_connection == 3
    assert terminal_error_frame(
        "backend_unavailable",
        retry_milliseconds=1250,
    ) == (
        "retry: 1250\n"
        "event: stream.error\n"
        'data: {"code":"backend_unavailable","retryable":true,'
        '"retry_milliseconds":1250}\n\n'
    )
    with pytest.raises(ValueError, match="machine-readable"):
        terminal_error_frame("not bounded\n")


def test_generic_contracts_write_reference_fields_only():
    task = _task()
    payload = task.model_dump(mode="json")

    assert payload["subject_ref"] == "application-1"
    assert "application_id" not in payload
    with pytest.raises(ValueError):
        ReviewTask.model_validate({**payload, "application_id": "legacy-application"})

    command_payload = _command().model_dump(mode="json")
    command_payload["expected_application_version"] = command_payload.pop(
        "expected_payload_version"
    )
    with pytest.raises(ValueError):
        DecisionCommand.model_validate(command_payload)


def test_more_info_starts_a_versioned_nonterminal_cycle():
    now = datetime.now(UTC)
    claimed = claim(
        _task(),
        ClaimCommand(reviewer_key="reviewer-1", expected_version=0, lease_seconds=60),
        now=now,
    )
    command = _command().model_copy(update={"outcome": DecisionOutcome.MORE_INFO_REQUIRED})
    decision = prepare_decision(claimed, command, now=now + timedelta(seconds=1))

    assert decision.task.state == ReviewState.MORE_INFO_REQUIRED
    assert decision.task.state.terminal is False
    assert decision.task.payload_version == 3
    reopened = reopen(
        decision.task,
        payload_version=4,
        expected_version=decision.task.version,
        now=now + timedelta(seconds=2),
    )
    assert reopened.state == ReviewState.OPEN
    assert reopened.cycle == 2
    assert reopened.decided_at is None
    with pytest.raises(ReviewConflict):
        reopen(
            decision.task,
            payload_version=3,
            expected_version=decision.task.version,
            now=now + timedelta(seconds=2),
        )
