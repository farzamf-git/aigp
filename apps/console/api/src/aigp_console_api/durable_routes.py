"""Executor actions on hook-up runs: list, retry, cancel, drain and rollback (plan WP EXE-9, gap 61).

Retry and cancel go through ``ExecutorActions`` on the Step Functions backend of the durable port
(``RedriveExecution`` and ``StopExecution``), with an ``Idempotency-Key`` on every action. Cancel
first cancels the run's open human-review tasks through the adopter's review adapter (task CAS),
so a later decision on that review is refused with 409 (H1). Only runs registered by a hook-up
document are actionable, and the caller must hold the document's application scope. These are AIGP's own
hook-up flow runs only (T9.15); a use case's own durable runs are the use case's job and never reach these routes.
A cancelled run's stage lease is freed by the T9.1 reconciler path: the next attempt's lease step
(``hookup_lambda._holder_settled``) reads the stopped execution and its settled stack and takes the lease at once.

Drain (``POST /v1/execute/durable/drain``) writes the existing ``DRAIN`` override through the one
overrides write path (DR20), with the use case as ``target_ref`` and the application as ``routing_scope``:
:func:`draining` refuses a new start while running executions finish. Only a use case with a registered
AIGP hook-up flow run can be drained here (T9.15). The durable backend is parked for prod, so cancel and
drain answer one typed 409 (``DURABLE_NOT_AVAILABLE_IN_PROFILE``) unless the hub head's ``HardeningMode`` switch is production
(the ``flow-cancel-drain`` PRODUCTION_ONLY edition rule, #814). Rollback is an explicit, approved action: it re-runs the
EXE-1 flow, on a new ``attempt_seq`` the server assigns (one above every attempt of the stage), with the previous kit digest that was approved for the same
stage. The approval is re-recorded by an approver who is not that kit's preparer. A retried rollback with the
same ``Idempotency-Key`` returns the run it started and starts no second one.
"""
from __future__ import annotations

import os
from datetime import datetime
from typing import Annotated

from fastapi import APIRouter, Depends, Header, HTTPException, Query
from pydantic import AwareDatetime, Field

from agentic_harness.control_plane.routing import AvailabilityAction, TargetAvailabilityOverride
from agentic_harness.control_plane.routing.resilience.fleet import blocking_overrides
from agentic_harness.core.clock import Clock, SystemClock
from agentic_harness.execution.durable.backends.stepfunctions import StepFunctionsRunBackend
from agentic_harness.execution.durable.errors import (
    DurableValidationError,
    IdempotencyConflictError,
    InvalidLifecycleTransitionError,
)
from agentic_harness.execution.durable.operations import (
    ActionReceipt,
    DurableRunBackend,
    ExecutorAction,
    ExecutorActions,
    ReviewCancellationPort,
    RunState,
)
from agentic_harness.shared.contracts import ImmutableSchema
from aigp_console_api.auth import ConsolePrincipal, resolve_principal
from aigp_console_api.contracts import WorkerDocument
from aigp_console_api.control_bundles import EditionValueUnset, hub_edition_value
from aigp_console_api.demo_mode import separation_of_duties_waiver
from aigp_console_api.hookup_routes import HookupFlowPort, HookupView, record_latest
from aigp_console_api.onboarding import hookup_flow as flow
from aigp_console_api.onboarding.workflow_windows import head_window_hours, stage_window_hours
from aigp_console_api.work import load_extension, put_once

Principal = Annotated[ConsolePrincipal, Depends(resolve_principal)]
IdempotencyKey = Annotated[str, Header(alias="Idempotency-Key", min_length=1, max_length=128)]


# A durable run of a hook-up flow.
class DurableRunView(ImmutableSchema):
    hookup_ref: str
    execution_arn: str
    state: str


# Cancel a run, with a reason.
class CancelRunRequest(ImmutableSchema):
    reason: str = Field(min_length=1, max_length=1000, pattern=r"\S")


# The receipt of a cancel or drain action.
class ActionReceiptView(ImmutableSchema):
    hookup_ref: str
    action: str
    state_after: str
    cancelled_review_refs: tuple[str, ...] = ()


# Roll a stage back; the server assigns the attempt.
class HookupRollbackRequest(ImmutableSchema):
    # Optional guard: when set, the attempt must still be above every attempt of the stage (else 409). Omit it and the
    # server assigns the next attempt; a client never computes it from a list it may only see part of.
    attempt_seq: int | None = Field(default=None, ge=1)


# Drain the hook-up flows of one use case.
class DrainFlowsRequest(ImmutableSchema):
    application_ref: str = Field(min_length=1, max_length=512)
    use_case_ref: str = Field(min_length=1, max_length=512)
    reason_code: str = Field(min_length=1, max_length=128, pattern=r"\S")
    expires_at: AwareDatetime


DURABLE_PROFILE_CODE = "DURABLE_NOT_AVAILABLE_IN_PROFILE"


# The #814 edition rule np_acceptance keys flow-cancel-drain on: the infra switch value decides, never the mode name.
PRODUCTION_ONLY = ("HardeningMode", "production")


def require_durable_profile(action: str) -> None:
    """Cancel and drain run only where the verified hub head's ``HardeningMode`` edition switch is production (T10.4:
    the head is its one owner, not hardening.toml); an unreadable head or a missing switch refuses too."""
    try:
        value = hub_edition_value(PRODUCTION_ONLY[0])
    except Exception:  # fail closed: no head, no action
        value = "unknown"
    if value != PRODUCTION_ONLY[1]:
        raise HTTPException(409, {"code": DURABLE_PROFILE_CODE, "profile": value,
                                  "message": f"{action} is not available in the {value} profile: the durable backend "
                                             "is parked for prod (gaps 61, 62). Nothing was changed."})


def draining(state, *, application_ref: str, use_case_ref: str, now: datetime) -> bool:
    """A live ``DRAIN`` (or ``DISABLE``) override on the use case blocks every new start."""
    return bool(blocking_overrides(tuple(state.overrides.values()), routing_scope=application_ref,
                                   target_refs=frozenset({use_case_ref}), observed_at=now))


class _StateLedger:
    """Receipts in the Console's hook-up state, one per idempotency key (first write wins)."""

    def __init__(self, documents) -> None:
        self._documents = documents

    def get(self, idempotency_key: str) -> ActionReceipt | None:
        document = self._documents.get(f"executor-action:{idempotency_key}")
        if document is None:
            return None
        values = document.attributes
        return ActionReceipt(values["idempotency_key"], ExecutorAction(values["action"]), values["run_ref"],
                             values["request_digest"], RunState(values["state_after"]),
                             tuple(values["cancelled_review_refs"]))

    def put_once(self, receipt: ActionReceipt) -> bool:
        ref = f"executor-action:{receipt.idempotency_key}"
        values = {"idempotency_key": receipt.idempotency_key, "action": receipt.action.value,
                  "run_ref": receipt.run_ref, "request_digest": receipt.request_digest,
                  "state_after": receipt.state_after.value, "cancelled_review_refs": list(receipt.cancelled_review_refs)}
        return put_once(self._documents, ref, WorkerDocument(document_ref=ref, attributes=values))


def _from_environment():
    """Hosted wiring; any missing value leaves the actions unconfigured (503)."""
    machine = os.environ.get("AIGP_HOOKUP_STATE_MACHINE_ARN")
    backend = reviews = None
    if machine:
        import boto3

        from agentic_harness.shared.aws import sdk_config

        config = sdk_config(connect_timeout=2, read_timeout=5, total_max_attempts=2)
        backend = StepFunctionsRunBackend(boto3.client("stepfunctions", region_name=machine.split(":")[3],
                                                       config=config), machine)
    if os.environ.get("AIGP_CONSOLE_HITL_CANCELLER"):
        reviews = load_extension("AIGP_CONSOLE_HITL_CANCELLER")
    return backend, reviews


def durable_router(state, authorize_scope, *, backend: DurableRunBackend | None = None,
                   reviews: ReviewCancellationPort | None = None, flow_port: HookupFlowPort | None = None,
                   approvals: flow.ApprovalTable | None = None, clock: Clock | None = None,
                   window_hours: int | None = None, overrides=None) -> APIRouter:
    """Routes of the Durable workflows screen: runs, retry, cancel, rollback and drain."""
    router = APIRouter(tags=["Durable runs"])
    if backend is None and reviews is None:
        backend, reviews = _from_environment()
    if flow_port is None and approvals is None:
        from aigp_console_api.hookup_routes import _from_environment as hookup_environment

        flow_port, approvals, _keys, _verifiers = hookup_environment()
    clock = clock or SystemClock()
    ledger = _StateLedger(state.hookups)

    def run(hookup_ref: str, principal: ConsolePrincipal, action: str) -> WorkerDocument:
        principal.require(action)
        document = state.hookups.get(hookup_ref)
        if document is None or not hookup_ref.startswith("hookup:") or not document.attributes.get("execution_arn"):
            raise HTTPException(404, "Durable run not found.")
        authorize_scope(principal, action, document.attributes["application_ref"])
        return document

    def actions() -> ExecutorActions:
        if backend is None or reviews is None:
            raise HTTPException(503, "Executor actions need the durable backend and the adopter's review adapter.")
        return ExecutorActions(backend, reviews, ledger)

    def receipt_view(hookup_ref: str, receipt: ActionReceipt) -> ActionReceiptView:
        return ActionReceiptView(hookup_ref=hookup_ref, action=receipt.action, state_after=receipt.state_after,
                                 cancelled_review_refs=receipt.cancelled_review_refs)

    def act(call):
        try:
            return call()
        except IdempotencyConflictError as error:
            raise HTTPException(409, "Idempotency key belongs to another request.") from error
        except InvalidLifecycleTransitionError as error:
            raise HTTPException(409, str(error)) from error
        except DurableValidationError as error:
            raise HTTPException(422, str(error)) from error

    @router.get("/v1/execute/durable/runs", response_model=list[DurableRunView])
    def list_runs(principal: Principal, application_ref: Annotated[str, Query(min_length=1, max_length=512)],
                  limit: Annotated[int, Query(ge=1, le=25)] = 25) -> list[DurableRunView]:
        principal.require("execute:read")
        authorize_scope(principal, "execute:read", application_ref)
        if backend is None:
            raise HTTPException(503, "The durable backend is not configured in this environment.")
        # Scope-local registered runs only; never the state machine's whole execution list. Newest first by the
        # integer attempt (a string sort put dev:3 after dev:29), and the limit applies after the sort.
        documents = sorted((item for ref, item in state.hookups.items()
                            if ref.startswith("hookup:") and item.attributes.get("application_ref") == application_ref
                            and item.attributes.get("execution_arn")),
                           key=lambda item: (-int(item.attributes["attempt_seq"]), item.document_ref))[:limit]
        return [DurableRunView(hookup_ref=item.document_ref, execution_arn=item.attributes["execution_arn"],
                               state=act(lambda item=item: backend.describe(item.attributes["execution_arn"])).state)
                for item in documents]

    @router.post("/v1/execute/durable/runs/{hookup_ref}/retry", response_model=ActionReceiptView)
    def retry(hookup_ref: str, principal: Principal, idempotency_key: IdempotencyKey) -> ActionReceiptView:
        document = run(hookup_ref, principal, "execute:resilience")
        executor = actions()
        return receipt_view(hookup_ref, act(lambda: executor.retry(
            document.attributes["execution_arn"], idempotency_key=idempotency_key,
            actor_ref=principal.identity.subject_key)))

    @router.post("/v1/execute/durable/runs/{hookup_ref}/cancel", response_model=ActionReceiptView)
    def cancel(hookup_ref: str, request: CancelRunRequest, principal: Principal,
               idempotency_key: IdempotencyKey) -> ActionReceiptView:
        document = run(hookup_ref, principal, "execute:resilience")
        require_durable_profile("Cancel")
        executor = actions()
        return receipt_view(hookup_ref, act(lambda: executor.cancel(
            document.attributes["execution_arn"], idempotency_key=idempotency_key,
            actor_ref=principal.identity.subject_key, cause=request.reason)))

    @router.post("/v1/execute/durable/drain", response_model=TargetAvailabilityOverride)
    def drain(request: DrainFlowsRequest, principal: Principal,
              idempotency_key: IdempotencyKey) -> TargetAvailabilityOverride:
        decision_ref = principal.require("execute:resilience", request.application_ref)
        authorize_scope(principal, "execute:resilience", request.application_ref)
        if not any(ref.startswith("hookup:") and item.attributes.get("application_ref") == request.application_ref
                   and item.attributes.get("use_case_ref") == request.use_case_ref
                   for ref, item in state.hookups.items()):
            raise HTTPException(404, "No AIGP hook-up flow is registered for this use case in this application.")
        require_durable_profile("Drain")
        if overrides is None:
            raise HTTPException(503, "The overrides write path is not configured in this environment.")
        return overrides.write(
            description=f"drain {request.application_ref} {request.use_case_ref}", require_gateway=False,
            target_ref=request.use_case_ref, routing_scope=request.application_ref, action=AvailabilityAction.DRAIN,
            reason_code=request.reason_code, expires_at=request.expires_at, expected_version=None,
            requested_by_ref=principal.identity.subject_key, authorization_decision_ref=decision_ref,
            idempotency_key=idempotency_key)

    @router.post("/v1/execute/hookups/{hookup_ref}/rollback", response_model=HookupView, status_code=201)
    def rollback(hookup_ref: str, principal: Principal, idempotency_key: IdempotencyKey,
                 request: HookupRollbackRequest | None = None) -> HookupView:
        principal.require("execute:approve")
        current = state.hookups.get(hookup_ref)
        if current is None or not hookup_ref.startswith("hookup:"):
            raise HTTPException(404, "Hook-up not found.")
        item = current.attributes
        authorize_scope(principal, "execute:approve", item["application_ref"])
        if flow_port is None or approvals is None:
            raise HTTPException(503, "The hook-up flow is not configured in this environment.")
        if draining(state, application_ref=item["application_ref"], use_case_ref=item["use_case_ref"], now=clock.now()):
            raise HTTPException(409, "The use case is draining; new runs are refused until the override ends.")
        prefix = f"hookup:{item['use_case_ref']}:{item['stage']}:"
        siblings = [doc for ref, doc in state.hookups.items() if ref.startswith(prefix)]
        requested = request.attempt_seq if request is not None else None
        for doc in siblings:  # a retried rollback restarts nothing new (same key, same run and name)
            if doc.attributes.get("rollback_of") == hookup_ref and (
                    doc.attributes.get("rollback_key") == idempotency_key or doc.attributes["attempt_seq"] == requested):
                return start(doc.attributes)
        highest = max(int(doc.attributes["attempt_seq"]) for doc in siblings)
        seq = highest + 1 if requested is None else requested
        if seq <= highest:
            raise HTTPException(409, "A rollback takes a new attempt_seq above every attempt of this stage.")
        target = f"{prefix}{seq}"
        previous = sorted((doc for doc in siblings if doc.attributes["attempt_seq"] < item["attempt_seq"]
                           and doc.attributes["kit_digest"] != item["kit_digest"]
                           and approvals.get(item["use_case_ref"], item["stage"], doc.attributes["kit_digest"])),
                          key=lambda doc: doc.attributes["attempt_seq"])
        if not previous:
            raise HTTPException(409, "No earlier kit digest was approved for this stage.")
        source = previous[-1].attributes
        # The rollback's approval records the waiver (flow.reapprove) when hardening.toml turns separation of duties off.
        separation_of_duties_waiver(principal.identity.subject_key == source["prepared_by"], HTTPException(
            403, "The approver may not be the preparer of the kit being restored."))
        try:
            hours = window_hours if window_hours is not None else stage_window_hours(head_window_hours())  # T10.4
        except EditionValueUnset as error:
            raise HTTPException(409, str(error)) from error
        try:
            flow.reapprove(approvals, use_case_ref=item["use_case_ref"], stage=item["stage"],
                           kit_digest=source["kit_digest"], approved_by=principal.identity.subject_key,
                           prepared_by=source["prepared_by"], clock=clock, window_hours=hours)
        except ValueError as error:
            raise HTTPException(403, str(error)) from error
        except flow.ApprovalMissing as error:
            raise HTTPException(409, str(error)) from error
        # The current release_seq keeps the stage lease monotonic; the digest is the earlier kit's.
        attributes = {**source, "hookup_ref": target, "attempt_seq": seq, "release_seq": item["release_seq"],
                      "rollback_of": hookup_ref, "rollback_key": idempotency_key,
                      "execution_name": flow.execution_name(item["use_case_ref"], item["stage"], seq)}
        attributes.pop("execution_arn", None)
        if not put_once(state.hookups, target, WorkerDocument(document_ref=target, attributes=attributes)):
            raise HTTPException(409, "This attempt_seq was taken concurrently; retry with a new Idempotency-Key.")
        return start(attributes)

    def start(attributes: dict) -> HookupView:
        if not attributes.get("execution_arn"):
            payload = {key: attributes[key] for key in ("use_case_ref", "stage", "kit_digest", "attempt_seq",
                                                        "release_seq", "inputs")}
            try:
                arn = flow_port.start(attributes["execution_name"], payload)
            except Exception as error:
                raise HTTPException(503, "StartExecution could not be confirmed. Retry; the name makes it idempotent.") from error
            attributes = {**attributes, "execution_arn": arn}
            ref = attributes["hookup_ref"]
            state.hookups[ref] = WorkerDocument(document_ref=ref, attributes=attributes)
            record_latest(state.hookups, use_case_ref=attributes["use_case_ref"],
                          stage=attributes["stage"], hookup_ref=ref)  # EXE-4 binds promotion to the latest run
        return HookupView(**{name: attributes.get(name) for name in HookupView.model_fields if name in attributes})

    return router


__all__ = ["DURABLE_PROFILE_CODE", "ActionReceiptView", "CancelRunRequest", "DrainFlowsRequest", "DurableRunView", "HookupRollbackRequest", "draining", "durable_router", "require_durable_profile"]
