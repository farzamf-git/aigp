"""Executor actions on the durable port (plan WP EXE-9): retry, cancel, replay, Step Functions backend."""

from __future__ import annotations

from datetime import UTC, datetime, timedelta

import pytest

from agentic_harness.execution.durable.backends.stepfunctions import StepFunctionsRunBackend
from agentic_harness.execution.durable.errors import (
    DurableValidationError,
    IdempotencyConflictError,
    InvalidLifecycleTransitionError,
)
from agentic_harness.execution.durable.operations import (
    ExecutorActions,
    InMemoryActionLedger,
    LocalRunBackend,
    RunState,
)
from agentic_harness.governance.hitl.contracts import (
    ClaimCommand,
    DecisionCommand,
    ReviewOutcome,
    ReviewSource,
    ReviewTask,
)
from agentic_harness.governance.hitl.lifecycle import transitions
from agentic_harness.governance.hitl.lifecycle.errors import (
    ReviewAlreadyResolved,
    ReviewConflict,
    ReviewLeaseDenied,
)
from agentic_harness_testing.aws_shapes import shaped

T0 = datetime(2026, 11, 4, 12, tzinfo=UTC)
MACHINE = "arn:aws:states:us-west-2:111122223333:stateMachine:aigp-np-hookup"
RUN = MACHINE.replace(":stateMachine:", ":execution:") + ":use-case-probe-dev-1"


class HitlReviews:
    """Review port over the HITL lifecycle: cancel through a version CAS, as an adopter would."""

    def __init__(self, *tasks: ReviewTask) -> None:
        self.tasks = {task.review_id: task for task in tasks}
        self.calls: list[str] = []

    def cancel_open_reviews(self, run_ref: str) -> tuple[str, ...]:
        """Cancel every open review of `run_ref` and return their IDs."""
        self.calls.append("reviews")
        cancelled = []
        for task in list(self.tasks.values()):
            if task.workflow_ref == run_ref and not task.state.terminal:
                updated = transitions.cancel(task, now=T0)
                if self.tasks[task.review_id].version != task.version:  # the CAS
                    raise ReviewConflict("review version changed")
                self.tasks[task.review_id] = updated
                cancelled.append(task.review_id)
        return tuple(cancelled)


class OrderedBackend(LocalRunBackend):
    """Local run backend that records when it stops a run, to check the cancel order."""

    def __init__(self, reviews: HitlReviews) -> None:
        super().__init__()
        self.reviews = reviews

    def cancel(self, run_ref, *, cause):
        """Record the stop, then cancel the run."""
        self.reviews.calls.append("stop")
        return super().cancel(run_ref, cause=cause)


def review(run_ref=RUN, review_id="review-1") -> ReviewTask:
    """An open review task for `run_ref`."""
    return ReviewTask(review_id=review_id, tenant_id="tenant:a", subject_ref="subject:a", workflow_ref=run_ref,
                      source=ReviewSource.QUALITY, category="deploy", payload_ref="payload:a", payload_version=0,
                      due_at=T0 + timedelta(hours=1), created_at=T0, updated_at=T0)


def wired(*tasks, state=RunState.RUNNING):
    """Executor actions over a backend with one run and the given review tasks."""
    reviews = HitlReviews(*tasks)
    backend = OrderedBackend(reviews)
    backend.add(RUN, state)
    return ExecutorActions(backend, reviews, InMemoryActionLedger()), backend, reviews


@pytest.mark.finding("H1")
def test_cancel_cancels_open_review_tasks_first_and_a_later_decision_is_refused():
    claimed = transitions.claim(review(), ClaimCommand(reviewer_key="reviewer:a", lease_seconds=600,
                                                       expected_version=0), now=T0)
    actions, backend, reviews = wired(claimed, review(run_ref="other-run", review_id="review-2"))
    receipt = actions.cancel(RUN, idempotency_key="cancel-1", actor_ref="executor:a", cause="operator")
    assert reviews.calls == ["reviews", "stop"]
    assert receipt.cancelled_review_refs == ("review-1",) and receipt.state_after is RunState.CANCELLED
    assert not reviews.tasks["review-2"].state.terminal  # another run's review is untouched
    decision = DecisionCommand(reviewer_key="reviewer:a", outcome=ReviewOutcome.APPROVED, rationale_digest="d",
                               expected_review_version=claimed.version, expected_payload_version=0,
                               idempotency_key="decide-1", resource_authorization_decision_id="authz:1")
    with pytest.raises((ReviewConflict, ReviewAlreadyResolved)):  # the HTTP layer maps both to 409
        transitions.resolve(reviews.tasks["review-1"], decision, now=T0)


@pytest.mark.finding("H2")
@pytest.mark.finding("H4")
def test_a_replay_returns_the_first_result_and_another_request_on_the_key_is_refused():
    actions, backend, _reviews = wired(state=RunState.FAILED)
    first = actions.retry(RUN, idempotency_key="retry-1", actor_ref="executor:a")
    backend.add(RUN, RunState.FAILED)  # the run failed again; a replay must not redrive twice
    assert actions.retry(RUN, idempotency_key="retry-1", actor_ref="executor:a") == first
    assert len(backend.redrive_tokens) == 1 and len(backend.redrive_tokens[0]) == 64
    with pytest.raises(IdempotencyConflictError):
        actions.cancel(RUN, idempotency_key="retry-1", actor_ref="executor:a", cause="operator")
    with pytest.raises(DurableValidationError):
        actions.retry(RUN, idempotency_key="bad\nkey", actor_ref="executor:a")


def test_only_a_failed_timed_out_or_cancelled_run_is_retried_and_a_settled_run_is_not_stopped():
    actions, backend, reviews = wired(state=RunState.RUNNING)
    with pytest.raises(InvalidLifecycleTransitionError):
        actions.retry(RUN, idempotency_key="retry-1", actor_ref="executor:a")
    backend.add(RUN, RunState.SUCCEEDED)
    assert actions.cancel(RUN, idempotency_key="c", actor_ref="e", cause="x").state_after is RunState.SUCCEEDED
    assert reviews.calls == ["reviews"]


def test_cancel_of_an_unknown_run_writes_no_review():
    actions, _backend, reviews = wired(review(run_ref="unknown"))
    with pytest.raises(DurableValidationError):
        actions.cancel("unknown", idempotency_key="c", actor_ref="e", cause="x")
    assert reviews.calls == []


@pytest.mark.finding("H5")
def test_a_review_lease_held_by_another_reviewer_is_refused_until_it_expires():
    task = transitions.claim(review(), ClaimCommand(reviewer_key="reviewer:a", lease_seconds=60,
                                                    expected_version=0), now=T0)
    other = ClaimCommand(reviewer_key="reviewer:b", lease_seconds=60, expected_version=task.version)
    with pytest.raises(ReviewLeaseDenied):
        transitions.claim(task, other, now=T0 + timedelta(seconds=30))
    assert transitions.claim(task, other, now=T0 + timedelta(seconds=61)).assigned_reviewer_key == "reviewer:b"


@shaped("stepfunctions")
class FakeStepFunctions:
    """Shape-checked fake Step Functions client for list, describe, redrive and stop."""

    def __init__(self, status="FAILED"):
        self.status, self.calls = status, []

    def list_executions(self, **kwargs):
        self.calls.append(("list", kwargs))
        return {"executions": [{"executionArn": RUN, "name": "use-case-probe-dev-1", "status": "ABORTED"},
                               {"executionArn": "arn:aws:states:us-west-2:1:execution:other:x", "name": "x",
                                "status": "RUNNING"}]}

    def describe_execution(self, *, executionArn):
        return {"executionArn": executionArn, "status": self.status}

    def redrive_execution(self, **kwargs):
        self.calls.append(("redrive", kwargs))
        return {"redriveDate": T0}

    def stop_execution(self, **kwargs):
        self.calls.append(("stop", kwargs))
        return {"stopDate": T0}


def test_the_step_functions_backend_maps_retry_to_redrive_and_cancel_to_stop():
    client = FakeStepFunctions()
    backend = StepFunctionsRunBackend(client, MACHINE)
    actions = ExecutorActions(backend, HitlReviews(), InMemoryActionLedger())
    assert [run.state for run in backend.list_runs(limit=10)] == [RunState.CANCELLED]  # foreign ARN dropped
    actions.retry(RUN, idempotency_key="retry-1", actor_ref="executor:a")
    client.status = "RUNNING"
    actions.cancel(RUN, idempotency_key="cancel-1", actor_ref="executor:a", cause="operator")
    redrive, stop = client.calls[1:]
    assert redrive == ("redrive", {"executionArn": RUN, "clientToken": redrive[1]["clientToken"]})
    assert stop == ("stop", {"executionArn": RUN, "error": "AIGP.ExecutorCancel", "cause": "operator"})


@pytest.mark.parametrize("arn", [
    "arn:aws:states:us-west-2:111122223333:execution:another-machine:run",
    MACHINE.replace(":stateMachine:", ":execution:") + ":a:b",
    MACHINE,
])
def test_the_step_functions_backend_refuses_a_run_of_another_machine(arn):
    client = FakeStepFunctions()
    with pytest.raises(DurableValidationError):
        StepFunctionsRunBackend(client, MACHINE).cancel(arn, cause="x")
    assert client.calls == []


def test_an_unknown_step_functions_status_fails_closed():
    with pytest.raises(DurableValidationError):
        StepFunctionsRunBackend(FakeStepFunctions(status="NEW"), MACHINE).describe(RUN)
