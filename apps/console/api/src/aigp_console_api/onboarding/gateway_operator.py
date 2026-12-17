"""The Control Gateway operator flow's task Lambda (T10.13): change a Gateway's interceptors or its policy engine
(attachment and mode) with two approvals and no deploy.

UpdateGateway replaces the whole Gateway configuration (any optional field left out is reset; bedrock-agentcore-control
service model and API reference), and AWS names no action or condition key per field, so the state machine (the only
principal that can assume the operator role) sends GetGateway's current values with only the requested fields changed.

``prepare`` refuses a request naming any field outside ALLOWED (the authorizer included) and returns its digest.
``park`` stores the digest and the flow's task token for the Controllers. ``approve`` needs two distinct approvers of
that exact digest, neither the preparer. ``build`` returns the UpdateGateway request (with ``restore``, the values before). ``verify``
compares the read-back with the values sent and writes the receipt: any difference returns DRIFT, and the state
machine sends the previous values back (build with restore) before it fails. ``finding`` records a Control finding for an
UpdateGateway call by any other principal (the CloudTrail EventBridge rule's target).
"""
from __future__ import annotations

import hashlib
import json
import logging
import os
from collections.abc import Mapping, MutableMapping
from typing import Any

LOGGER = logging.getLogger(__name__)

ALLOWED = ("InterceptorConfigurations", "PolicyEngineConfiguration")
MODES = ("LOG_ONLY", "ENFORCE")  # GatewayPolicyEngineMode
# UpdateGateway's request members in Step Functions' PascalCase (GatewayIdentifier aside). GetGateway returns each one
# that is set; every one returned is sent back unchanged unless the request names it.
UPDATE_FIELDS = ("Name", "Description", "RoleArn", "ProtocolType", "ProtocolConfiguration", "AuthorizerType",
                 "AuthorizerConfiguration", "KmsKeyArn", "CustomTransformConfiguration", "InterceptorConfigurations",
                 "PolicyEngineConfiguration", "ExceptionLevel", "WafConfiguration", "DomainOverride",
                 "WorkloadIdentityTemplateArn")


class FieldNotAllowed(ValueError):
    """The request names a Gateway field the operator flow does not own."""


class ApprovalRefused(PermissionError):
    """Fewer than two distinct approvers of the exact digest, or the preparer approved."""


def request_digest(request: Mapping[str, Any]) -> str:
    """Return the sha256 digest of the request's gateway, fields and preparer: the value approvers sign."""
    body = {"gateway_id": request["gateway_id"], "fields": request["fields"], "prepared_by": request["prepared_by"]}
    return "sha256:" + hashlib.sha256(json.dumps(body, sort_keys=True, separators=(",", ":")).encode()).hexdigest()


def validate(request: Mapping[str, Any]) -> dict:
    """Return the request if it names only ALLOWED fields; raise FieldNotAllowed otherwise."""
    fields = request.get("fields")
    if not isinstance(fields, Mapping) or not fields:
        raise FieldNotAllowed("the request names no field")
    other = sorted(set(fields) - set(ALLOWED))
    if other:
        raise FieldNotAllowed(f"the request names fields the operator flow does not own: {', '.join(other)}")
    engine = fields.get("PolicyEngineConfiguration")
    if engine is not None and (not isinstance(engine, Mapping) or set(engine) != {"Arn", "Mode"}
                               or engine["Mode"] not in MODES):
        raise FieldNotAllowed(f"PolicyEngineConfiguration needs exactly Arn and Mode (one of {', '.join(MODES)})")
    if not request.get("gateway_id") or not request.get("prepared_by"):
        raise FieldNotAllowed("the request needs gateway_id and prepared_by")
    return {"gateway_id": request["gateway_id"], "fields": dict(fields), "prepared_by": request["prepared_by"]}


def check_approvals(request: Mapping[str, Any], approvals: list[Mapping[str, Any]],
                    separation_of_duties: str | None = None) -> list[str]:
    """``separation_of_duties``: the Console's waiver label (hardening.toml off, "off (demo)"), sent with the task
    token only the Console role may send; then the preparer may approve and one approval is enough."""
    digest = request_digest(request)
    approvers = {item.get("approver") for item in approvals if item.get("digest") == digest and item.get("approver")}
    if request["prepared_by"] in approvers and not separation_of_duties:
        raise ApprovalRefused(f"the preparer {request['prepared_by']} cannot approve {digest}")
    if len(approvers) < (1 if separation_of_duties else 2):
        raise ApprovalRefused(f"{digest} needs two distinct approvers, has {sorted(approvers)}")
    return sorted(approvers)


def update_request(gateway_id: str, current: Mapping[str, Any], fields: Mapping[str, Any] | None = None) -> dict:
    """GetGateway's current values with only ``fields`` changed (None removes one: no interceptor or no engine)."""
    out = {"GatewayIdentifier": gateway_id, **{key: current[key] for key in UPDATE_FIELDS if key in current}}
    for key, value in (fields or {}).items():
        if value is None:
            out.pop(key, None)
        else:
            out[key] = value
    return out


def differences(before: Mapping[str, Any], after: Mapping[str, Any], fields: Mapping[str, Any]) -> list[str]:
    """Fields whose read-back is not the value sent: unchanged ones against before, requested ones against the request."""
    expected = update_request("", before, fields)
    return sorted(key for key in UPDATE_FIELDS if expected.get(key) != after.get(key))


def step_prepare(event, _store):
    """Validate the flow input and return it with its digest."""
    request = validate(event["input"])
    return {"request": request, "digest": request_digest(request)}


def step_park(event, store):
    """Store the request and the flow's task token under its digest for the Controllers."""
    store[event["digest"]] = {"request": event["request"], "task_token": event["task_token"]}
    return {"parked": event["digest"]}


def step_approve(event, _store):
    """Check two distinct approvers of the exact digest, neither the preparer."""
    approval = event["approval"]
    return {"approvers": check_approvals(validate(event["request"]), approval.get("approvals") or [],
                                         approval.get("separation_of_duties"))}


def step_build(event, _store):
    """Return the UpdateGateway request: the requested fields, or the previous values on restore."""
    request = validate(event["request"])  # restore: the values before, unchanged (the read-back differed)
    fields = None if event.get("restore") else request["fields"]
    return {"update": update_request(request["gateway_id"], event["current"], fields)}


def step_verify(event, receipts):
    """Compare the read-back with the values sent, write the receipt and report DRIFT on any difference."""
    request, before, after = validate(event["request"]), event["before"], event["after"]
    changed = differences(before, after, request["fields"])
    status = "DRIFT" if changed else "CLEAN"
    receipt = {"digest": request_digest(request), "request": request, "approvers": event.get("approvers") or [],
               "before": {key: before.get(key) for key in ALLOWED}, "after": {key: after.get(key) for key in ALLOWED},
               "status": status, "differences": changed}
    receipts[receipt["digest"]] = receipt
    return {"status": status, "differences": changed, "receipt": receipt["digest"]}


def step_finding(event, _store):
    """Log a Control finding for a Gateway update made by another principal."""
    detail = event.get("event", {}).get("detail", {})
    finding = {"kind": "control-finding", "rule": "gateway-update-by-other-principal",
               "event_id": detail.get("eventID"), "principal": detail.get("userIdentity", {}).get("arn"),
               "gateway": (detail.get("requestParameters") or {}).get("gatewayIdentifier")}
    LOGGER.warning(json.dumps(finding, sort_keys=True))
    return finding


STEPS = {"prepare": step_prepare, "park": step_park, "approve": step_approve, "build": step_build,
         "verify": step_verify, "finding": step_finding}


def dispatch(event: Mapping[str, Any], store: MutableMapping[str, Any]) -> dict:
    """Run the step the event names; an unknown step raises ValueError."""
    step = STEPS.get(event.get("step", ""))
    if step is None:
        raise ValueError(f"unknown gateway operator step {event.get('step')!r}")
    return step(event, store)


class TableStore(MutableMapping):  # pragma: no cover - AWS wiring, live rung
    """kind gateway_operations in the Console state table (pk kind, sk digest, document JSON)."""

    def __init__(self, table, kind):
        self._table, self._kind = table, kind

    def __getitem__(self, key):
        item = self._table.get_item(Key={"pk": self._kind, "sk": key}, ConsistentRead=True).get("Item")
        if item is None:
            raise KeyError(key)
        return json.loads(item["document"])

    def __setitem__(self, key, value):
        self._table.put_item(Item={"pk": self._kind, "sk": key, "document": json.dumps(value, sort_keys=True)})

    def __delitem__(self, key):
        raise NotImplementedError("operations and receipts are kept")

    def __iter__(self):
        raise NotImplementedError

    def __len__(self):
        raise NotImplementedError


def handler(event, _context):  # pragma: no cover - thin Lambda entry point
    """Lambda entry point: dispatch against the Console state table."""
    import boto3

    kind = "gateway_receipts" if event.get("step") == "verify" else "gateway_operations"
    table = boto3.resource("dynamodb", region_name=os.environ["AWS_REGION"]).Table(
        os.environ["AIGP_GATEWAY_OPERATOR_CONSOLE_STATE_TABLE"])
    return dispatch(event, TableStore(table, kind))


__all__ = ["ALLOWED", "ApprovalRefused", "FieldNotAllowed", "STEPS", "UPDATE_FIELDS", "check_approvals",
           "differences", "dispatch", "handler", "request_digest", "update_request", "validate"]
