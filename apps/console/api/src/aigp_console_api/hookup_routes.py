"""Hook-up flow routes (plan WP EXE-1): the Console verifies a kit, records the approval and starts the flow.

The Console runs no effects. It verifies the Build-signed kit, records the stage approval in the
flow's approval table, calls ``StartExecution`` with the deterministic name
``{use case}-{stage}-{attempt_seq}`` (a lost response is retried idempotently) and shows status
from ``DescribeExecution``. "Request re-approval" writes a fresh approval for the same digest and
sends the parked task token, so the same execution continues at its unfinished step. These routes
sit beside the old onboarding routes; SIM-2 deletes the old ones.
"""
from __future__ import annotations

import base64
import json
import os
from typing import Annotated, Any

from fastapi import APIRouter, Depends, HTTPException
from pydantic import Field

from agentic_harness.core.clock import Clock, SystemClock
from agentic_harness.shared.contracts import ImmutableSchema
from aigp_console_api.auth import ConsolePrincipal, resolve_principal
from aigp_console_api.contracts import WorkerDocument
from aigp_console_api.control_bundles import EditionValueUnset
from aigp_console_api.onboarding import hookup_flow as flow
from aigp_console_api.onboarding import promotion
from aigp_console_api.onboarding.kit_verifier import KitVerificationError, verify_kit
from aigp_console_api.onboarding.workflow_windows import head_window_hours, stage_window_hours
from aigp_console_api.work import put_once

Principal = Annotated[ConsolePrincipal, Depends(resolve_principal)]
_REF = Field(min_length=1, max_length=512)


# Prepare a hook-up of a use case stage.
class HookupPrepareRequest(ImmutableSchema):
    application_ref: str = _REF
    use_case_ref: str = _REF
    stage: str = Field(pattern=r"^[A-Za-z_][A-Za-z0-9_]{0,63}$")
    attempt_seq: int = Field(ge=1)
    kit_envelope: str = Field(min_length=1, max_length=4 * 1024 * 1024)  # base64 of the DSSE envelope bytes
    inputs: dict[str, Any]  # the S3 pins the flow's Lambda reads; never authority


# A hook-up attempt and its flow state.
class HookupView(ImmutableSchema):
    hookup_ref: str
    use_case_ref: str
    stage: str
    kit_digest: str
    execution_name: str
    prepared_by: str
    attempt_seq: int | None = None  # the attempt the server assigned (a rollback's is one above every attempt)
    execution_arn: str | None = None
    status: str | None = None
    not_after: str | None = None
    rollback_of: str | None = None  # set only by the rollback route, persisted with the attempt


class HookupFlowPort:
    """The Step Functions calls the Console makes (``StartExecution``, ``DescribeExecution``, ``SendTaskSuccess``)."""

    def __init__(self, client, state_machine_arn: str) -> None:
        self._client, self._arn = client, state_machine_arn

    def start(self, name: str, payload: dict) -> str:
        """Start the hook-up state machine and return the execution ARN."""
        body = json.dumps(payload, sort_keys=True, separators=(",", ":"))
        try:
            return self._client.start_execution(stateMachineArn=self._arn, name=name, input=body)["executionArn"]
        except self._client.exceptions.ExecutionAlreadyExists:
            # A lost response: the same name with the same input is the same execution.
            arn = self._arn.replace(":stateMachine:", ":execution:") + f":{name}"
            if self._client.describe_execution(executionArn=arn).get("input") != body:
                raise
            return arn

    def status(self, arn: str) -> str:
        """The execution's status."""
        return self._client.describe_execution(executionArn=arn)["status"]

    def outcome(self, arn: str) -> tuple[str, str | None]:
        """The execution's status and output."""
        execution = self._client.describe_execution(executionArn=arn)
        return execution["status"], execution.get("output")

    def resume(self, task_token: str, output: dict) -> None:
        """Resume a parked task with its output."""
        self._client.send_task_success(taskToken=task_token, output=json.dumps(output))


def latest_ref(use_case_ref: str, stage: str) -> str:
    """The pointer to the hook-up whose execution started last for this stage."""
    return f"hookup-latest:{use_case_ref}:{stage}"


def record_latest(documents, *, use_case_ref: str, stage: str, hookup_ref: str) -> None:
    """Point the stage's latest-hook-up document at this hook-up."""
    ref = latest_ref(use_case_ref, stage)
    documents[ref] = WorkerDocument(document_ref=ref, attributes={"hookup_ref": hookup_ref})


def _from_environment():
    """Hosted wiring; any missing value leaves the routes unconfigured (503), never half-wired."""
    names = ("AIGP_HOOKUP_STATE_MACHINE_ARN", "AIGP_HOOKUP_APPROVAL_TABLE", "AIGP_HOOKUP_KEYS_BY_ARTIFACT_TYPE",
             "AIGP_HOOKUP_KIT_KEY_ARN")
    machine, table, keys, kit_key = (os.environ.get(name) for name in names)
    if not all((machine, table, keys, kit_key)):
        return None, None, None, None
    import boto3

    from agentic_harness.shared.aws import sdk_config
    from aigp_console_api.onboarding.hookup_lambda import KmsSignatureVerifier

    config = sdk_config(connect_timeout=2, read_timeout=5, total_max_attempts=2)
    region = machine.split(":")[3]
    return (HookupFlowPort(boto3.client("stepfunctions", region_name=region, config=config), machine),
            flow.ApprovalTable(boto3.resource("dynamodb", region_name=region, config=config).Table(table)),
            json.loads(keys), {kit_key: KmsSignatureVerifier(boto3.client("kms", region_name=region, config=config))})


def hookup_router(state, authorize_scope, *, flow_port: HookupFlowPort | None = None,
                  approvals: flow.ApprovalTable | None = None, kit_keys: dict[str, str] | None = None,
                  verifiers: dict | None = None, clock: Clock | None = None, window_hours: int | None = None) -> APIRouter:
    """Routes that prepare, approve, retry and read hook-ups."""
    router = APIRouter(tags=["Hook-up flow"])
    if flow_port is None and approvals is None:
        flow_port, approvals, kit_keys, verifiers = _from_environment()
    clock = clock or SystemClock()

    def configured():
        if flow_port is None or approvals is None or not kit_keys or not verifiers:
            raise HTTPException(503, "The hook-up flow is not configured in this environment.")
        return flow_port, approvals

    def hours() -> int:
        if window_hours is not None:
            return window_hours
        try:
            return stage_window_hours(head_window_hours())  # T10.4: from the verified hub head's edition
        except EditionValueUnset as error:
            raise HTTPException(409, str(error)) from error

    def load(hookup_ref: str, principal: ConsolePrincipal, action: str) -> WorkerDocument:
        principal.require(action)
        document = state.hookups.get(hookup_ref)
        if document is None or not hookup_ref.startswith("hookup:"):
            raise HTTPException(404, "Hook-up not found.")
        authorize_scope(principal, action, document.attributes["application_ref"])
        return document

    def latest_run(use_case_ref: str, stage: str) -> WorkerDocument | None:
        """The hook-up whose execution started last for this stage (set on approve)."""
        pointer = state.hookups.get(latest_ref(use_case_ref, stage))
        return None if pointer is None else state.hookups.get(pointer.attributes["hookup_ref"])

    def bind(port: HookupFlowPort, *, stages: tuple[str, ...], use_case_ref: str, stage: str, kit_digest: str,
             bound: promotion.StageEvidence | None = None) -> tuple[promotion.StageEvidence | None, WorkerDocument | None]:
        """EXE-4: the evidence of the stage before that this stage binds, read fresh from Step Functions."""
        before = promotion.previous_stage(stages, stage)
        run = latest_run(use_case_ref, before) if before else None
        evidence = None
        if run is not None:
            arn = run.attributes["execution_arn"]
            status, output = port.outcome(arn)
            evidence = promotion.stage_evidence(stage=before, kit_digest=run.attributes["kit_digest"],
                                                execution_arn=arn, status=status, output=output)
        try:
            return promotion.require_promotion(stages=stages, stage=stage, kit_digest=kit_digest,
                                               latest_previous=evidence, bound=bound), run
        except promotion.PromotionRefused as error:
            raise HTTPException(409, str(error)) from error

    def view(document: WorkerDocument, status: str | None = None, not_after: str | None = None) -> HookupView:
        fields = {name: document.attributes.get(name) for name in HookupView.model_fields if name in document.attributes}
        return HookupView(**{**fields, "status": status, "not_after": not_after})

    @router.post("/v1/execute/hookups", response_model=HookupView, status_code=201)
    def prepare(request: HookupPrepareRequest, principal: Principal) -> HookupView:
        principal.require("execute:prepare")
        authorize_scope(principal, "execute:prepare", request.application_ref)
        port, _table = configured()
        try:
            kit = verify_kit(base64.b64decode(request.kit_envelope, validate=True), key_by_artifact_type=kit_keys,
                             verifiers=verifiers)
        except (KitVerificationError, ValueError) as error:
            raise HTTPException(422, f"The hook-up kit failed verification: {error}") from error
        if kit.use_case_ref != request.use_case_ref or request.stage not in kit.stages:
            raise HTTPException(422, "The kit belongs to another use case or does not list this stage.")
        bound, before = bind(port, stages=kit.stages, use_case_ref=request.use_case_ref, stage=request.stage,
                             kit_digest=kit.digest)
        if before is not None and before.attributes["inputs"].get("bundle") != request.inputs.get("bundle"):
            # D8: every stage deploys on the bundle the release was approved against; the flow's preflight
            # refuses the kit only if a newer bundle's deterministic checks fail it.
            raise HTTPException(409, "A release deploys every stage on the bundle pin of its first stage.")
        ref = f"hookup:{request.use_case_ref}:{request.stage}:{request.attempt_seq}"
        document = WorkerDocument(document_ref=ref, attributes={
            "hookup_ref": ref, "application_ref": request.application_ref, "use_case_ref": request.use_case_ref,
            "stage": request.stage, "attempt_seq": request.attempt_seq, "release_seq": kit.release_seq,
            "kit_digest": kit.digest, "prepared_by": principal.identity.subject_key, "inputs": request.inputs,
            "kit_stages": list(kit.stages), "promoted_from": None if bound is None else bound.model_dump(mode="json"),
            "execution_name": flow.execution_name(request.use_case_ref, request.stage, request.attempt_seq)})
        if not put_once(state.hookups, ref, document):
            existing = state.hookups[ref]
            if existing.attributes.get("kit_digest") != kit.digest:
                raise HTTPException(409, "This attempt already holds another kit; use a new attempt_seq.")
            document = existing
        return view(document)

    @router.post("/v1/execute/hookups/{hookup_ref}/approve", response_model=HookupView)
    def approve(hookup_ref: str, principal: Principal) -> HookupView:
        document = load(hookup_ref, principal, "execute:approve")
        port, table = configured()
        item = document.attributes
        bound = promotion.StageEvidence.model_validate(item["promoted_from"]) if item.get("promoted_from") else None
        if bound is not None:  # D2: refused once the stage before has re-run since this promotion was prepared
            bind(port, stages=tuple(item["kit_stages"]), use_case_ref=item["use_case_ref"], stage=item["stage"],
                 kit_digest=item["kit_digest"], bound=bound)
        try:
            approval = flow.record_approval(table, use_case_ref=item["use_case_ref"], stage=item["stage"],
                                            kit_digest=item["kit_digest"], approved_by=principal.identity.subject_key,
                                            prepared_by=item["prepared_by"], clock=clock, window_hours=hours(),
                                            promoted_from=bound)
        except ValueError as error:
            raise HTTPException(403, str(error)) from error
        except (flow.ApprovalExpired, flow.ApprovalMissing) as error:
            raise HTTPException(409, str(error)) from error
        payload = {key: item[key] for key in ("use_case_ref", "stage", "kit_digest", "attempt_seq", "release_seq",
                                              "inputs")}
        # EXE-9: a drained use case starts no new run (local import: durable_routes imports this module).
        from aigp_console_api.durable_routes import draining

        if draining(state, application_ref=item["application_ref"], use_case_ref=item["use_case_ref"], now=clock.now()):
            raise HTTPException(409, "The use case is draining; new runs are refused until the override ends.")
        try:
            arn = port.start(item["execution_name"], payload)
        except Exception as error:
            raise HTTPException(503, "StartExecution could not be confirmed. Retry; the name makes it idempotent.") from error
        updated = document.model_copy(update={"attributes": {**item, "execution_arn": arn}})
        state.hookups[hookup_ref] = updated
        record_latest(state.hookups, use_case_ref=item["use_case_ref"], stage=item["stage"],
                      hookup_ref=hookup_ref)
        return view(updated, not_after=approval.not_after.isoformat())

    @router.post("/v1/execute/hookups/{hookup_ref}/reapprove", response_model=HookupView)
    def reapprove(hookup_ref: str, principal: Principal) -> HookupView:
        document = load(hookup_ref, principal, "execute:approve")
        port, table = configured()
        item = document.attributes
        try:
            fresh, token = flow.reapprove(table, use_case_ref=item["use_case_ref"], stage=item["stage"],
                                          kit_digest=item["kit_digest"], approved_by=principal.identity.subject_key,
                                          prepared_by=item["prepared_by"], clock=clock, window_hours=hours())
        except ValueError as error:
            raise HTTPException(403, str(error)) from error
        except flow.ApprovalMissing as error:
            raise HTTPException(409, str(error)) from error
        if token is not None:
            from botocore.exceptions import ClientError

            try:
                port.resume(token, {"approval_seq": fresh.approval_seq})
            except ClientError as error:  # the token stays stored; AWS's refusal goes back unchanged
                details, metadata = error.response.get("Error", {}), error.response.get("ResponseMetadata", {})
                raise HTTPException(metadata.get("HTTPStatusCode", 502), {
                    "aws_error_code": details.get("Code"), "message": details.get("Message"),
                    "request_id": metadata.get("RequestId")}) from error
            flow.clear_task_token(table, fresh)  # False: the run parked again with a newer token, which stays
        return view(document, not_after=fresh.not_after.isoformat())

    @router.get("/v1/execute/hookups/{hookup_ref}", response_model=HookupView)
    def status(hookup_ref: str, principal: Principal) -> HookupView:
        document = load(hookup_ref, principal, "execute:read")
        arn = document.attributes.get("execution_arn")
        if arn is None:
            return view(document, status="NOT_STARTED")
        port, _table = configured()
        return view(document, status=port.status(arn))

    return router


__all__ = ["HookupFlowPort", "HookupPrepareRequest", "HookupView", "hookup_router", "latest_ref", "record_latest"]
