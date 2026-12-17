"""Gateway operator routes (T10.13): a Controller prepares a change to a Gateway's interceptors or policy engine,
two other Controllers approve its exact digest, and the second distinct approval resumes the parked execution.

The Console only starts the flow (``StartExecution``, named by the digest so a lost response retries idempotently),
records approvals and sends the parked task token (``SendTaskSuccess``) once two distinct approvers, neither the
preparer, approved; the flow's approve step checks the same rule again. A third approval after that is refused.
"""
from __future__ import annotations

import os
from collections.abc import Mapping
from typing import Annotated, Any

from fastapi import APIRouter, Depends, HTTPException
from pydantic import Field

from agentic_harness.shared.contracts import ImmutableSchema
from aigp_console_api.auth import ConsolePrincipal, resolve_principal
from aigp_console_api.contracts import EvidenceProjection, WorkerDocument
from aigp_console_api.demo_mode import separation_of_duties_waiver
from aigp_console_api.hookup_routes import HookupFlowPort
from aigp_console_api.onboarding import gateway_operator as operator
from aigp_console_api.work import put_once, replace_version, utc_now

Principal = Annotated[ConsolePrincipal, Depends(resolve_principal)]
RECEIPT_PREFIX = "gateway-operation-receipt:"  # state.evidence, the validation-evidence partition the API writes
PREFIX = "gateway-operation:"  # kept in state.hookups (the API-written partition the role may write)


# A Gateway field change for the operator flow.
class GatewayOperationRequest(ImmutableSchema):
    scope_ref: str = Field(min_length=1, max_length=512)
    gateway_id: str = Field(min_length=1, max_length=512)
    fields: dict[str, Any]  # only InterceptorConfigurations and PolicyEngineConfiguration (operator.validate)


# A parked or finished Gateway operation.
class GatewayOperationView(ImmutableSchema):
    operation_ref: str
    scope_ref: str
    digest: str
    request: dict[str, Any]
    prepared_by: str
    approvers: list[str]
    resumed: bool
    separation_of_duties: str | None = None  # "off (demo)": the preparer approved alone (hardening.toml)
    execution_arn: str
    status: str | None = None
    receipt: dict[str, Any] | None = None


def _from_environment():
    """Hosted wiring; an unset state machine ARN leaves the routes unconfigured (503)."""
    machine, table = os.environ.get("AIGP_GATEWAY_OPERATOR_STATE_MACHINE_ARN"), os.environ.get("AIGP_CONSOLE_STATE_TABLE")
    if not machine or not table:
        return None, None, None
    import boto3

    from agentic_harness.shared.aws import sdk_config

    config = sdk_config(connect_timeout=2, read_timeout=5, total_max_attempts=2)
    region = machine.split(":")[3]
    states = boto3.resource("dynamodb", region_name=region, config=config).Table(table)
    return (HookupFlowPort(boto3.client("stepfunctions", region_name=region, config=config), machine),
            operator.TableStore(states, "gateway_operations"), operator.TableStore(states, "gateway_receipts"))


def gateway_operator_router(state, authorize_scope, *, flow_port: HookupFlowPort | None = None,
                            parked: Mapping[str, Any] | None = None,
                            receipts: Mapping[str, Any] | None = None, bundle_publisher=None) -> APIRouter:
    """Routes that prepare, approve and read Gateway operator changes."""
    router = APIRouter(tags=["Gateway operator flow"])
    if flow_port is None:
        flow_port, parked, receipts = _from_environment()

    def configured() -> HookupFlowPort:
        if flow_port is None or parked is None or receipts is None:
            raise HTTPException(503, "The Gateway operator flow is not configured in this environment.")
        return flow_port

    def copy_receipt(item: dict, receipt: dict | None) -> None:
        """The flow's receipt (written by its verify step to the state table) copied as evidence: pinned create-only
        in the bundle bucket and indexed in state.evidence, like the T10.8 publish receipts. Copied on first read."""
        ref = RECEIPT_PREFIX + item["digest"].removeprefix("sha256:")
        if receipt is None or bundle_publisher is None or ref in state.evidence:
            return
        pin = bundle_publisher.pin_evidence(receipt)
        put_once(state.evidence, ref, EvidenceProjection(
            evidence_ref=ref, journey_ref="gateway-operation", category="gateway-operation",
            outcome="passed" if receipt.get("status") == "CLEAN" else "failed", producer="control:gateway-operator",
            observed_at=utc_now(), attributes={**receipt, "scope_ref": item["scope_ref"],
                                               "prepared_by": item["prepared_by"], "receipt": pin.model_dump()}))

    def view(item: dict, status: str | None = None, receipt: dict | None = None) -> GatewayOperationView:
        return GatewayOperationView(**{key: item[key] for key in GatewayOperationView.model_fields if key in item},
                                    status=status, receipt=receipt)

    def load(operation_ref: str, principal: ConsolePrincipal, action: str) -> dict:
        document = state.hookups.get(PREFIX + operation_ref)
        if document is None:
            raise HTTPException(404, "Gateway operation not found.")
        authorize_scope(principal, action, document.attributes["scope_ref"])
        return dict(document.attributes)

    @router.post("/v1/control/gateway-operations", response_model=GatewayOperationView, status_code=201)
    def prepare(request: GatewayOperationRequest, principal: Principal) -> GatewayOperationView:
        authorize_scope(principal, "control:activate", request.scope_ref)
        port = configured()
        try:
            body = operator.validate({"gateway_id": request.gateway_id, "fields": request.fields,
                                      "prepared_by": principal.identity.subject_key})
        except operator.FieldNotAllowed as error:
            raise HTTPException(422, str(error)) from error
        digest = operator.request_digest(body)
        ref = digest.removeprefix("sha256:")
        try:
            arn = port.start(f"gw-{ref}", body)  # the flow's input is the request itself
        except Exception as error:
            raise HTTPException(503, "StartExecution could not be confirmed. Retry; the name makes it idempotent.") from error
        item = {"operation_ref": ref, "scope_ref": request.scope_ref, "digest": digest, "request": body,
                "prepared_by": body["prepared_by"], "approvers": [], "resumed": False, "execution_arn": arn}
        if not put_once(state.hookups, PREFIX + ref, WorkerDocument(document_ref=PREFIX + ref, attributes=item)):
            item = dict(state.hookups[PREFIX + ref].attributes)  # the same digest: the same operation
        return view(item)

    def write(operation_ref: str, document: WorkerDocument, item: dict) -> bool:
        """Conditional on the read version (state.put_if_version on DynamoDB); False when another write won."""
        key = PREFIX + operation_ref
        try:
            replace_version(state.hookups, key, WorkerDocument(document_ref=key, attributes=item,
                                                               version=document.version + 1), document.version)
        except HTTPException:
            return False
        return True

    @router.post("/v1/control/gateway-operations/{operation_ref}/approve", response_model=GatewayOperationView)
    def approve(operation_ref: str, principal: Principal) -> GatewayOperationView:
        load(operation_ref, principal, "control:activate")
        port = configured()
        approver = principal.identity.subject_key
        for _attempt in range(3):  # a lost CAS re-reads, so concurrent approvals both count
            document = state.hookups[PREFIX + operation_ref]
            item = dict(document.attributes)
            # Separation of duties off (hardening.toml): the preparer's own approval is the one approval needed.
            waiver = separation_of_duties_waiver(approver == item["prepared_by"], HTTPException(
                403, f"The preparer cannot approve {item['digest']}."))
            needed = 1 if waiver or item.get("separation_of_duties") else 2
            if approver not in item["approvers"]:
                if item["resumed"] or len(item["approvers"]) >= 2:
                    raise HTTPException(409, "Two distinct approvers already approved; the flow has resumed.")
                item["approvers"] = sorted({*item["approvers"], approver})
                if waiver:
                    item["separation_of_duties"] = waiver
                if not write(operation_ref, document, item):
                    continue
                document = state.hookups[PREFIX + operation_ref]
            if len(item["approvers"]) < needed or item["resumed"]:
                return view(item)
            token = (parked.get(item["digest"]) or {}).get("task_token")
            if token is None:
                raise HTTPException(409, "Approved, but the execution has not parked its task token yet. Approve again to resume.")
            # claim the resume first so two concurrent approvers never send the token twice
            if not write(operation_ref, document, {**item, "resumed": True}):
                continue
            try:
                port.resume(token, {"approvals": [{"approver": who, "digest": item["digest"]}
                                                  for who in item["approvers"]],
                                    "separation_of_duties": item.get("separation_of_duties")})
            except Exception as error:
                claimed = state.hookups[PREFIX + operation_ref]
                write(operation_ref, claimed, item)  # release the claim; approving again retries the resume
                raise HTTPException(503, "SendTaskSuccess could not be confirmed. Approve again to retry.") from error
            return view({**item, "resumed": True})
        raise HTTPException(409, "This operation kept changing. Reload before approving again.")

    @router.get("/v1/control/gateway-operations/{operation_ref}", response_model=GatewayOperationView)
    def status(operation_ref: str, principal: Principal) -> GatewayOperationView:
        item = load(operation_ref, principal, "control:read")
        port = configured()
        receipt = receipts.get(item["digest"])
        copy_receipt(item, receipt)
        return view(item, status=port.status(item["execution_arn"]), receipt=receipt)

    return router


__all__ = ["GatewayOperationRequest", "GatewayOperationView", "gateway_operator_router"]
