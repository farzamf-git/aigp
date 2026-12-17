"""Executor actions on hook-up runs (plan WP EXE-9): retry, cancel, drain and rollback routes."""

from __future__ import annotations

from datetime import UTC, datetime, timedelta

import pytest
from botocore.exceptions import ClientError
from fastapi import FastAPI, HTTPException
from fastapi.testclient import TestClient

from agentic_harness.control_plane.routing import TargetAvailabilityOverride
from agentic_harness.core.clock import FixedClock
from agentic_harness.execution.durable.operations import LocalRunBackend, RunState
from agentic_harness.shared.identity import PrincipalIdentity, PrincipalType
from apps.console.api.tests.aws_shapes import shaped
from aigp_console_api import operations
from aigp_console_api.auth import ConsolePrincipal, resolve_principal
from aigp_console_api.contracts import ReviewProjection, WorkerDocument
from aigp_console_api.durable_routes import draining, durable_router
from aigp_console_api.hookup_routes import HookupFlowPort, hookup_router, latest_ref, record_latest
from aigp_console_api.onboarding import hookup_flow as flow
from aigp_console_api.operations_contracts import HumanDecisionRequest
from aigp_console_api.state import ConsoleState

T0 = datetime(2026, 11, 5, 9, 0, tzinfo=UTC)
PAST = datetime(2026, 1, 1, tzinfo=UTC)  # before any wall clock the decision check reads
APP = "application:reference"
MACHINE = "arn:aws:states:us-west-2:111122223333:stateMachine:aigp-np-hookup"
OLD, NEW = "sha256:" + "a" * 64, "sha256:" + "b" * 64


@pytest.fixture(autouse=True)
def production_profile(hub_edition):
    """Cancel and drain act only where the hub head's HardeningMode is production (#814); the demo refusal has its own test."""
    hub_edition["HardeningMode"] = "production"


def arn(name: str) -> str:
    """The execution ARN for a run name on the test state machine."""
    return MACHINE.replace(":stateMachine:", ":execution:") + ":" + name


class FakeTable:
    """Fake DynamoDB table keyed by pk and sk, with conditional puts."""
    def __init__(self):
        self.items = {}

    def get_item(self, *, Key, ConsistentRead):
        """Return a copy of the item, if stored."""
        item = self.items.get((Key["pk"], Key["sk"]))
        return {"Item": dict(item)} if item else {}

    def put_item(self, *, Item, ConditionExpression, ExpressionAttributeValues=None):
        """Store the item if the create or approval-sequence condition holds, else raise."""
        key, current = (Item["pk"], Item["sk"]), self.items.get((Item["pk"], Item["sk"]))
        ok = current is None if ConditionExpression == "attribute_not_exists(pk)" else (
            current is not None and current["approval_seq"] == ExpressionAttributeValues[":expected"])
        if not ok:
            raise ClientError({"Error": {"Code": "ConditionalCheckFailedException"}}, "PutItem")
        self.items[key] = dict(Item)


@shaped("stepfunctions")
class FakeStepFunctions:
    """Fake Step Functions client that records started executions."""
    class exceptions:
        """The Step Functions exceptions the routes catch."""
        class ExecutionAlreadyExists(Exception):
            """Step Functions duplicate execution name error."""
            pass

    def __init__(self):
        self.started = []

    def start_execution(self, *, stateMachineArn, name, input):
        """Record the execution and return its ARN."""
        self.started.append((name, input))
        return {"executionArn": arn(name)}

    def describe_execution(self, *, executionArn):
        """Report the execution as running."""
        return {"status": "RUNNING"}


class StateReviews:
    """The adopter's review adapter: cancels the run's open reviews in its repository (here the projection)."""

    def __init__(self, state):
        self.state, self.calls = state, []

    def cancel_open_reviews(self, run_ref):
        """Cancel the run's open human reviews in Console state and return their refs."""
        self.calls.append(run_ref)
        refs = [ref for ref, item in self.state.reviews.items()
                if item.payload_ref == run_ref and item.state in {"open", "pending", "escalated"}]
        for ref in refs:
            self.state.reviews[ref] = self.state.reviews[ref].model_copy(update={"state": "cancelled"})
        return tuple(refs)


def principal(subject, actions=("execute:read", "execute:approve", "execute:resilience")):
    """A human principal with execute actions on the test application."""
    return ConsolePrincipal(identity=PrincipalIdentity(principal_type=PrincipalType.HUMAN, subject_key=subject,
                                                       identity_provider="local"),
                            actions=frozenset(actions), scope_refs=frozenset({APP}))


def hookup(state, attempt, digest, *, prepared_by="actor:preparer", status=None):
    """Store a hook-up document for the given attempt and kit digest."""
    ref = f"hookup:use-case:probe:dev:{attempt}"
    name = flow.execution_name("use-case:probe", "dev", attempt)
    state.hookups[ref] = WorkerDocument(document_ref=ref, attributes={
        "hookup_ref": ref, "application_ref": APP, "use_case_ref": "use-case:probe", "stage": "dev",
        "attempt_seq": attempt, "release_seq": attempt, "kit_digest": digest, "prepared_by": prepared_by,
        "inputs": {"pin": attempt}, "execution_name": name, "execution_arn": arn(name)})
    return ref


@pytest.fixture
def wired():
    state, table, sfn, backend = ConsoleState(), flow.ApprovalTable(FakeTable()), FakeStepFunctions(), LocalRunBackend()
    reviews = StateReviews(state)
    app = FastAPI()
    app.include_router(durable_router(state, lambda *args: None, backend=backend, reviews=reviews,
                                      flow_port=HookupFlowPort(sfn, MACHINE), approvals=table,
                                      clock=FixedClock(T0), window_hours=4))
    actor = {"value": principal("actor:executor")}
    app.dependency_overrides[resolve_principal] = lambda: actor["value"]
    return TestClient(app), state, table, sfn, backend, actor


def decide(state):
    """Try to approve the first review and return the refusal."""
    review = state.reviews["review:1"]
    request = HumanDecisionRequest(expected_digest=operations._digest(review.model_dump(mode="json")),
                                   decision="approve", reason="late")
    with pytest.raises(HTTPException) as refused:
        operations.decide_human_review(state, review, request, "reviewer:a", "authz:1", "decide-1",
                                       principal("reviewer:a"))  # OBS-1 L2 pool check runs after these refusals
    return refused.value.status_code


def test_cancel_cancels_the_open_review_first_and_a_decision_on_it_is_409(wired, monkeypatch):
    monkeypatch.delenv("AIGP_CONSOLE_HITL_RESOLVER", raising=False)
    client, state, _table, _sfn, backend, _actor = wired
    ref = hookup(state, 1, OLD)
    run = backend.add(arn(flow.execution_name("use-case:probe", "dev", 1)))
    state.reviews["review:1"] = ReviewProjection(review_ref="review:1", scope_ref=APP, state="pending",
                                                 task_type="deploy", created_at=PAST, payload_ref=run.run_ref)
    assert decide(state) == 503  # pending: it would reach the adopter's resolver
    response = client.post(f"/v1/execute/durable/runs/{ref}/cancel", json={"reason": "operator stop"},
                           headers={"Idempotency-Key": "cancel-1"})
    assert response.status_code == 200, response.text
    assert response.json()["cancelled_review_refs"] == ["review:1"] and response.json()["state_after"] == "cancelled"
    assert decide(state) == 409


def test_retry_redrives_once_and_a_replay_returns_the_first_receipt(wired):
    client, state, _table, _sfn, backend, _actor = wired
    ref = hookup(state, 1, OLD)
    backend.add(arn(flow.execution_name("use-case:probe", "dev", 1)), RunState.FAILED)
    first = client.post(f"/v1/execute/durable/runs/{ref}/retry", headers={"Idempotency-Key": "retry-1"})
    again = client.post(f"/v1/execute/durable/runs/{ref}/retry", headers={"Idempotency-Key": "retry-1"})
    assert first.status_code == again.status_code == 200 and first.json() == again.json()
    assert len(backend.redrive_tokens) == 1
    other = client.post(f"/v1/execute/durable/runs/{ref}/cancel", json={"reason": "x"},
                        headers={"Idempotency-Key": "retry-1"})
    assert other.status_code == 409
    listed = client.get("/v1/execute/durable/runs", params={"application_ref": APP})
    assert [item["state"] for item in listed.json()] == ["running"]


def test_actions_without_the_review_adapter_fail_closed():
    state = ConsoleState()
    hookup(state, 1, OLD)
    app = FastAPI()
    app.include_router(durable_router(state, lambda *args: None, backend=LocalRunBackend(), reviews=None,
                                      flow_port=None, approvals=None))
    app.dependency_overrides[resolve_principal] = lambda: principal("actor:executor")
    response = TestClient(app).post("/v1/execute/durable/runs/hookup:use-case:probe:dev:1/cancel",
                                    json={"reason": "x"}, headers={"Idempotency-Key": "k"})
    assert response.status_code == 503


def test_an_unregistered_run_or_a_missing_permission_is_refused(wired):
    client, state, _table, _sfn, _backend, actor = wired
    assert client.post("/v1/execute/durable/runs/hookup:none/retry", headers={"Idempotency-Key": "k"}).status_code == 404
    ref = hookup(state, 1, OLD)
    actor["value"] = principal("actor:reader", actions=("execute:read",))
    assert client.post(f"/v1/execute/durable/runs/{ref}/retry", headers={"Idempotency-Key": "k"}).status_code == 403


def drain_override(minutes=30):
    """A drain override on the probe use case that expires after the given minutes."""
    return TargetAvailabilityOverride(
        override_ref="override:drain", target_ref="use-case:probe", routing_scope=APP, action="drain",
        reason_code="drain", expires_at=T0 + timedelta(minutes=minutes), version=1,
        requested_by_ref="actor:executor", authorization_decision_ref="authz:1", created_at=T0 - timedelta(minutes=1))


def test_a_drain_override_blocks_new_starts_only_while_it_is_live():
    state = ConsoleState()
    state.overrides["override:drain"] = drain_override()
    assert draining(state, application_ref=APP, use_case_ref="use-case:probe", now=T0)
    assert not draining(state, application_ref=APP, use_case_ref="use-case:other", now=T0)
    assert not draining(state, application_ref=APP, use_case_ref="use-case:probe", now=T0 + timedelta(hours=1))


def approve(table, digest, prepared_by="actor:preparer", approved_by="actor:approver", at=T0 - timedelta(days=1)):
    """Record a hook-up approval for the digest at a fixed time."""
    flow.record_approval(table, use_case_ref="use-case:probe", stage="dev", kit_digest=digest, approved_by=approved_by,
                         prepared_by=prepared_by, clock=FixedClock(at), window_hours=4)


def test_rollback_reruns_the_flow_on_the_previous_approved_digest_with_a_new_attempt(wired):
    client, state, table, sfn, _backend, _actor = wired
    hookup(state, 1, OLD)
    current = hookup(state, 2, NEW)
    approve(table, OLD)
    approve(table, NEW)
    response = client.post(f"/v1/execute/hookups/{current}/rollback", headers=KEY)
    assert response.status_code == 201, response.text
    assert response.json()["kit_digest"] == OLD and response.json()["execution_name"].endswith("-dev-3")
    assert len(sfn.started) == 1 and '"release_seq":2' in sfn.started[0][1] and '"pin":1' in sfn.started[0][1]
    renewed = table.get("use-case:probe", "dev", OLD)
    assert renewed.approved_by == "actor:executor" and renewed.not_after > T0  # re-approved, same digest
    replay = client.post(f"/v1/execute/hookups/{current}/rollback", headers=KEY)
    assert replay.status_code == 201 and len(sfn.started) == 1


KEY = {"Idempotency-Key": "rollback-1"}


def test_runs_list_newest_first_by_the_integer_attempt_and_limit_after_the_sort(wired):
    # np 12 Dec: a string sort listed ...dev:29, dev:3, dev:30 and the 25 cut hid attempts up to 57.
    client, state, _table, _sfn, backend, _actor = wired
    for attempt in range(1, 58):
        hookup(state, attempt, OLD)
        backend.add(arn(flow.execution_name("use-case:probe", "dev", attempt)))
    listed = client.get("/v1/execute/durable/runs", params={"application_ref": APP}).json()
    assert [int(item["hookup_ref"].rsplit(":", 1)[1]) for item in listed] == list(range(57, 32, -1))
    few = client.get("/v1/execute/durable/runs", params={"application_ref": APP, "limit": 3}).json()
    assert [item["hookup_ref"] for item in few] == [f"hookup:use-case:probe:dev:{n}" for n in (57, 56, 55)]


def test_rollback_takes_the_attempt_above_the_max_server_side_and_a_retry_starts_no_second_run(wired):
    client, state, table, sfn, _backend, _actor = wired
    for attempt in range(1, 57):
        hookup(state, attempt, OLD)
    current = hookup(state, 57, NEW)
    approve(table, OLD)
    first = client.post(f"/v1/execute/hookups/{current}/rollback", headers=KEY)
    assert first.status_code == 201, first.text
    assert first.json()["hookup_ref"] == "hookup:use-case:probe:dev:58" and first.json()["attempt_seq"] == 58
    again = client.post(f"/v1/execute/hookups/{current}/rollback", headers=KEY)
    assert again.status_code == 201 and again.json() == first.json() and len(sfn.started) == 1
    stale = client.post(f"/v1/execute/hookups/{current}/rollback", json={"attempt_seq": 33},
                        headers={"Idempotency-Key": "stale"})
    assert stale.status_code == 409 and len(sfn.started) == 1  # an old client's guess is refused, never run
    assert client.post(f"/v1/execute/hookups/{current}/rollback").status_code == 422  # the key is required


def test_rollback_is_refused_without_an_earlier_approval_by_the_preparer_on_a_used_attempt_or_while_draining(wired):
    client, state, table, sfn, _backend, actor = wired
    hookup(state, 1, OLD)
    current = hookup(state, 2, NEW)
    assert client.post(f"/v1/execute/hookups/{current}/rollback", headers=KEY).status_code == 409
    approve(table, OLD)
    assert client.post(f"/v1/execute/hookups/{current}/rollback", json={"attempt_seq": 2}, headers=KEY).status_code == 409
    actor["value"] = principal("actor:preparer")
    assert client.post(f"/v1/execute/hookups/{current}/rollback", headers=KEY).status_code == 403
    actor["value"] = principal("actor:executor")
    state.overrides["override:drain"] = drain_override()
    assert client.post(f"/v1/execute/hookups/{current}/rollback", headers=KEY).status_code == 409
    assert sfn.started == []


def test_rollback_moves_the_latest_run_pointer_to_the_rollback_attempt(wired):
    client, state, table, _sfn, _backend, _actor = wired
    hookup(state, 1, OLD)
    current = hookup(state, 2, NEW)
    record_latest(state.hookups, use_case_ref="use-case:probe", stage="dev", hookup_ref=current)
    approve(table, OLD)
    approve(table, NEW)
    response = client.post(f"/v1/execute/hookups/{current}/rollback", headers=KEY)
    assert response.status_code == 201, response.text
    pointer = state.hookups[latest_ref("use-case:probe", "dev")]
    assert pointer.attributes["hookup_ref"] == response.json()["hookup_ref"] == "hookup:use-case:probe:dev:3"


def test_rollback_runs_and_their_later_get_name_the_hook_up_they_roll_back(wired):
    client, state, table, sfn, _backend, _actor = wired
    client.app.include_router(hookup_router(state, lambda *args: None, flow_port=HookupFlowPort(sfn, MACHINE),
                                            approvals=table, kit_keys={"k": "v"}, verifiers={"k": object()}))
    hookup(state, 1, OLD)
    current = hookup(state, 2, NEW)
    approve(table, OLD)
    approve(table, NEW)
    back = client.post(f"/v1/execute/hookups/{current}/rollback", headers=KEY).json()
    forward = client.post(f"/v1/execute/hookups/{back['hookup_ref']}/rollback", headers={"Idempotency-Key": "f"}).json()
    assert (back["rollback_of"], forward["rollback_of"]) == (current, back["hookup_ref"])
    assert forward["kit_digest"] == NEW
    for run in (back, forward):
        assert client.get(f"/v1/execute/hookups/{run['hookup_ref']}").json()["rollback_of"] == run["rollback_of"]


def test_cancel_stops_the_run_with_a_receipt_and_its_stage_lease_goes_to_the_next_attempt(wired):
    # T9.15: cancel is StopExecution (ABORTED); the T9.1 reconciler path (hookup_lambda._holder_settled) then hands
    # the stopped run's lease to the next attempt at once, without waiting for lease_until.
    from types import SimpleNamespace

    from aigp_console_api.onboarding import hookup_lambda, leases

    client, state, _table, _sfn, backend, _actor = wired
    ref = hookup(state, 1, OLD)
    run_arn = arn(flow.execution_name("use-case:probe", "dev", 1))
    backend.add(run_arn)
    documents, clock = {}, FixedClock(T0)
    lease = dict(use_case_ref="use-case:probe", stage="dev", kit_digest=OLD, clock=clock, ttl=timedelta(days=7))
    leases.acquire(documents, release_seq=1, attempt_seq=1, **lease)
    response = client.post(f"/v1/execute/durable/runs/{ref}/cancel", json={"reason": "stuck run"},
                           headers={"Idempotency-Key": "cancel-1"})
    assert response.status_code == 200 and response.json()["state_after"] == "cancelled"
    assert backend.describe(run_arn).state is RunState.CANCELLED
    receipt = state.hookups["executor-action:cancel-1"].attributes
    assert (receipt["action"], receipt["run_ref"], receipt["state_after"]) == ("cancel", run_arn, "cancelled")

    aborted = {"CANCELLED": "ABORTED"}  # the Step Functions status of a stopped execution
    deps = SimpleNamespace(
        executions=SimpleNamespace(describe_execution=lambda *, executionArn: {
            "status": aborted.get(backend.describe(executionArn).state.name, "RUNNING")}),
        stacks=SimpleNamespace(describe_stacks=lambda *, StackName: {"Stacks": [{"StackStatus": "UPDATE_COMPLETE"}]}))
    settled = hookup_lambda._holder_settled({"execution_arn": arn("next")}, deps)
    taken = leases.acquire(documents, release_seq=2, attempt_seq=2, holder_settled=settled,
                           **{**lease, "kit_digest": NEW})
    assert taken.attempt_seq == 2  # the cancelled run's lease is free now


@pytest.mark.parametrize("setting", [False, True, None])  # off, on, missing (owner 2026-12-12)
def test_the_switch_lets_the_preparer_roll_back_its_own_kit_only_when_off(wired, separation_of_duties, setting,
                                                                          monkeypatch):
    monkeypatch.setenv("AIGP_HARDENING_MODE", "demo")  # the label names the profile
    separation_of_duties(setting)
    client, state, table, sfn, _backend, actor = wired
    hookup(state, 1, OLD)
    current = hookup(state, 2, NEW)
    approve(table, OLD)
    actor["value"] = principal("actor:preparer")
    response = client.post(f"/v1/execute/hookups/{current}/rollback", headers=KEY)
    assert response.status_code == (201 if setting is False else 403), response.text
    if setting is False:
        assert table.get("use-case:probe", "dev", OLD).separation_of_duties == "off (demo)"


class FakeOverrides:
    """The DR20 overrides write path: records the write, answers the record."""

    def __init__(self):
        self.writes = []

    def write(self, *, description, require_gateway=True, **override):
        """Record the override write and return a drain override with its expiry and requester."""
        self.writes.append((description, require_gateway, override))
        return drain_override().model_copy(update={"expires_at": override["expires_at"],
                                                   "requested_by_ref": override["requested_by_ref"]})


DRAIN = {"application_ref": APP, "use_case_ref": "use-case:probe", "reason_code": "operator-drain",
         "expires_at": (T0 + timedelta(hours=1)).isoformat()}


def drain_app(overrides, actor="actor:executor", actions=("execute:read", "execute:resilience")):
    """An app with only the durable routes, the given overrides writer and actor."""
    state = ConsoleState()
    app = FastAPI()
    app.include_router(durable_router(state, lambda *args: None, backend=LocalRunBackend(), reviews=None,
                                      flow_port=None, approvals=None, overrides=overrides))
    app.dependency_overrides[resolve_principal] = lambda: principal(actor, actions)
    return TestClient(app), state


def test_drain_and_cancel_answer_the_typed_profile_refusal_in_the_demo_profile(hub_edition):
    hub_edition["HardeningMode"] = "demo"
    overrides = FakeOverrides()
    client, state = drain_app(overrides)
    ref = hookup(state, 1, OLD)
    drained = client.post("/v1/execute/durable/drain", json=DRAIN, headers={"Idempotency-Key": "drain-1"})
    cancelled = client.post(f"/v1/execute/durable/runs/{ref}/cancel", json={"reason": "x"},
                            headers={"Idempotency-Key": "cancel-1"})
    assert drained.status_code == cancelled.status_code == 409
    assert drained.json()["detail"]["code"] == cancelled.json()["detail"]["code"] == "DURABLE_NOT_AVAILABLE_IN_PROFILE"
    assert drained.json()["detail"]["profile"] == "demo" and overrides.writes == []


def test_an_unreadable_profile_refuses_drain(monkeypatch):
    from aigp_console_api import durable_routes

    monkeypatch.setattr(durable_routes, "hub_edition_value", lambda name: (_ for _ in ()).throw(RuntimeError("no head")))
    client, state = drain_app(FakeOverrides())
    hookup(state, 1, OLD)
    response = client.post("/v1/execute/durable/drain", json=DRAIN, headers={"Idempotency-Key": "drain-1"})
    assert response.status_code == 409 and response.json()["detail"]["profile"] == "unknown"


def test_production_drain_writes_one_drain_override_for_an_aigp_flow_only():
    overrides = FakeOverrides()
    client, state = drain_app(overrides)
    other = {**DRAIN, "use_case_ref": "use-case:not-hooked-up"}
    assert client.post("/v1/execute/durable/drain", json=other, headers={"Idempotency-Key": "d"}).status_code == 404
    hookup(state, 1, OLD)
    response = client.post("/v1/execute/durable/drain", json=DRAIN, headers={"Idempotency-Key": "drain-1"})
    assert response.status_code == 200, response.text
    (description, require_gateway, written), = overrides.writes
    assert require_gateway is False and written["action"] == "drain" and written["target_ref"] == "use-case:probe"
    assert written["routing_scope"] == APP and written["idempotency_key"] == "drain-1"
    assert written["requested_by_ref"] == "actor:executor"


def test_drain_without_the_grant_or_the_write_path_fails_closed():
    client, state = drain_app(FakeOverrides(), actions=("execute:read",))
    hookup(state, 1, OLD)
    assert client.post("/v1/execute/durable/drain", json=DRAIN, headers={"Idempotency-Key": "d"}).status_code == 403
    client, state = drain_app(None)
    hookup(state, 1, OLD)
    assert client.post("/v1/execute/durable/drain", json=DRAIN, headers={"Idempotency-Key": "d"}).status_code == 503
