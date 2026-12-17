"""T10.12: add a model to a use case through one Control route, with a receipt and no deployment.

The route runs four steps and keeps one receipt (an evidence item) per add: (1) the provisioning flow's task Lambda
creates the tagged application profile from the system profile; (2) the hook-up flow's task Lambda creates the
Gateway Inference target that names it (onboarding/model_route.py, so the Console role holds no Bedrock or Gateway
write); (3) the use case's Cedar permits go through the T10.11 policy service (publish, LOG_ONLY first); (4) a new
use-case record version carries the profile in its model list, the client version the Controller approves (T8.4).
Before each profile and Gateway target write the route records a create-only approval of that exact step in the
hook-up approval table, which the task step checks itself (model_route.require_route_approval).
Removal reverses the receipt in the opposite order. A failed step still writes the receipt with what it created,
so removal can reverse a partial add. The live test call belongs to the live check.
"""
from __future__ import annotations

import json
import os
from collections.abc import Callable, Mapping
from datetime import timedelta
from typing import Any

from fastapi import APIRouter, HTTPException
from pydantic import Field

from agentic_harness.shared.contracts import ImmutableSchema
from aigp_console_api.contracts import EvidenceProjection, utc_now
from aigp_console_api.policy_routes import (
    GatewayPolicyService,
    PolicyText,
    Principal,
    PublishPolicies,
    RemovePolicies,
)
from aigp_console_api.use_case_registry import PrepareUseCase, UseCaseRecord, prepare
from aigp_console_api.work import commit_records

Step = Callable[[str, Mapping[str, Any]], dict]  # (step, payload) -> the task Lambda's result
_REASON = Field(min_length=1, max_length=500)
_SCOPE = Field(min_length=1, max_length=512)
APPROVAL_WINDOW = timedelta(minutes=15)  # one synchronous add or remove; a later replay of the step is refused


# Add a Bedrock inference profile as a model route of a use case.
class AddModel(ImmutableSchema):
    system_profile_arn: str = Field(
        pattern=r"^arn:aws[a-z-]*:bedrock:[a-z0-9-]+:[0-9]{12}:inference-profile/[A-Za-z0-9.:-]{1,128}$")
    scope_ref: str = _SCOPE  # the use case's environment scope, whose recorded policy set takes the permits
    expected_head_version: int = Field(ge=1)
    permits: tuple[PolicyText, ...] = Field(min_length=1, max_length=20)
    attempt: int = Field(default=1, ge=1, le=20)  # a retried failed add takes a new attempt (new receipt, new tokens)
    reason: str = _REASON


# Remove a model route by its add receipt.
class RemoveModel(ImmutableSchema):
    receipt_ref: str = Field(pattern=r"^model-route:[a-z][a-z0-9-]{0,31}:[0-9a-f]{10}:[0-9]{1,2}$")
    reason: str = _REASON


# The receipt of a model-route change.
class ModelRouteResult(ImmutableSchema):
    receipt_ref: str
    attributes: dict[str, Any]


def _record_body(head: UseCaseRecord, model_routes: tuple[str, ...], reason: str) -> PrepareUseCase:
    fields = set(PrepareUseCase.model_fields) - {"use_case", "reason"}
    return PrepareUseCase(**{name: getattr(head, name) for name in fields}, reason=reason,
                          use_case=head.use_case.model_copy(update={"model_routes": model_routes}))


class ModelRouteService:
    """Adds and removes model routes through the provisioning and hook-up steps."""
    def __init__(self, state, *, policies: GatewayPolicyService, provisioning: Step | None,
                 hookup: Step | None, approvals=None) -> None:
        self._state, self._policies, self._provisioning, self._hookup = state, policies, provisioning, hookup
        self._approvals = approvals  # hookup_flow.ApprovalTable: the step approvals the hook-up steps check

    def _ports(self) -> tuple[Step, Step]:
        if self._provisioning is None or self._hookup is None or self._approvals is None:
            raise HTTPException(503, "The model route's task Lambdas are not configured for this Console.")
        return self._provisioning, self._hookup

    def _approve(self, ref: str, step: str, head: UseCaseRecord, actor: str, **bound: Any) -> dict[str, Any]:
        self._approvals.put_model_route({"use_case_id": head.use_case.id, "ref": ref, "step": step, **bound,
                                         "record_version": head.version, "approved_by": actor,
                                         "not_after": (utc_now() + APPROVAL_WINDOW).isoformat()})
        return {"use_case_id": head.use_case.id, "receipt_ref": ref, **bound}

    def _head(self, use_case_id: str, scope_ref: str) -> UseCaseRecord:
        head = self._state.use_cases.get(use_case_id)
        if head is None or head.status != "approved":
            raise HTTPException(404, f"Use case {use_case_id} has no approved record.")
        if scope_ref not in {head.use_case.environment_scope_ref(name) for name in head.environments}:
            raise HTTPException(422, f"{scope_ref} is not an environment scope of {use_case_id}.")
        return head

    def _write(self, ref: str, category: str, outcome: str, attributes: dict) -> ModelRouteResult:
        evidence = EvidenceProjection(evidence_ref=ref, journey_ref=f"journey:model-route-{attributes['use_case_id']}",
                                      category=category, outcome=outcome, producer="control:model-route",
                                      observed_at=utc_now(), attributes=attributes)
        commit_records(self._state, (("evidence", ref, evidence, None),))  # create-only: one receipt per attempt
        return ModelRouteResult(receipt_ref=ref, attributes=attributes)

    def add(self, use_case_id: str, request: AddModel, actor: str) -> ModelRouteResult:
        """Add the model route and record its receipt."""
        from aigp_console_api.onboarding.model_route import route_suffix

        provisioning, hookup = self._ports()
        head = self._head(use_case_id, request.scope_ref)
        ref = f"model-route:{use_case_id}:{route_suffix(use_case_id, request.system_profile_arn)}:{request.attempt}"
        if self._state.evidence.get(ref) is not None:
            raise HTTPException(409, f"{ref} exists; a retry takes the next attempt.")
        event = {"use_case_id": use_case_id, "system_profile_arn": request.system_profile_arn,
                 "attempt": request.attempt}
        receipt: dict[str, Any] = {**event, "scope_ref": request.scope_ref, "approver": actor, "reason": request.reason,
                                   "test_call": "the live check"}
        try:
            receipt.update(provisioning("model_profile", {**event, **self._approve(
                f"{ref}:profile", "model_profile", head, actor, system_profile_arn=request.system_profile_arn,
                attempt=request.attempt)}))
            receipt.update(hookup("model_target", {**event, **self._approve(
                ref, "model_target", head, actor, system_profile_arn=request.system_profile_arn,
                attempt=request.attempt, profile_arn=receipt["profile_arn"])}))
            current = self._policies.view(request.scope_ref).policies
            operation = self._policies.publish(PublishPolicies(
                scope_ref=request.scope_ref, expected_head_version=request.expected_head_version, reason=request.reason,
                policies=(*(PolicyText(name=item.name, language=item.language, statement=item.statement)
                            for item in current), *request.permits)), actor)
            receipt.update(permits=[item.name for item in request.permits], policy_operation_ref=operation.operation_ref)
            record = prepare(self._state, _record_body(
                head, (*head.use_case.model_routes, receipt["profile_arn"]), request.reason), actor)
            receipt.update(client_version=record.version, client_status=record.status)
        except Exception as error:
            receipt["failure"] = error.detail if isinstance(error, HTTPException) else f"{type(error).__name__}: {error}"
            self._write(ref, "model-route-add", "failed", receipt)
            raise HTTPException(502, {"receipt_ref": ref, "failure": receipt["failure"]}) from error
        return self._write(ref, "model-route-add", "passed", receipt)

    def receipt(self, ref: str) -> EvidenceProjection:
        """The add receipt, or 404."""
        added = self._state.evidence.get(ref)
        if added is None or added.category != "model-route-add":
            raise HTTPException(404, f"No model-route receipt {ref}.")
        return added

    def remove(self, use_case_id: str, request: RemoveModel, actor: str) -> ModelRouteResult:
        """Remove the model route its add receipt names."""
        provisioning, hookup = self._ports()
        added = self.receipt(request.receipt_ref)
        if added.attributes["use_case_id"] != use_case_id:
            raise HTTPException(404, f"{use_case_id} has no model-route receipt {request.receipt_ref}.")
        source = added.attributes
        head = self._head(use_case_id, source["scope_ref"])
        receipt: dict[str, Any] = {"use_case_id": use_case_id, "added": request.receipt_ref, "approver": actor,
                                   "reason": request.reason}
        try:  # the add in reverse; each step only when the add got that far
            if source.get("client_version") is not None and source["profile_arn"] in head.use_case.model_routes:
                record = prepare(self._state, _record_body(head, tuple(
                    item for item in head.use_case.model_routes if item != source["profile_arn"]), request.reason), actor)
                receipt.update(client_version=record.version, client_status=record.status)
            if source.get("permits"):
                operation = self._policies.remove(RemovePolicies(scope_ref=source["scope_ref"],
                                                                 names=tuple(source["permits"]), reason=request.reason), actor)
                receipt.update(permits=source["permits"], policy_operation_ref=operation.operation_ref)
            if source.get("target_id"):
                receipt.update(target=hookup("model_target_remove", self._approve(
                    f"{request.receipt_ref}:removed", "model_target_remove", head, actor,
                    target_id=source["target_id"])))
            if source.get("profile_arn"):
                receipt.update(profile=provisioning("model_profile_remove", self._approve(
                    f"{request.receipt_ref}:removed:profile", "model_profile_remove", head, actor,
                    profile_arn=source["profile_arn"])))
        except Exception as error:
            receipt["failure"] = error.detail if isinstance(error, HTTPException) else f"{type(error).__name__}: {error}"
            self._write(f"{request.receipt_ref}:removed", "model-route-remove", "failed", receipt)
            raise HTTPException(502, {"receipt_ref": f"{request.receipt_ref}:removed",
                                      "failure": receipt["failure"]}) from error
        return self._write(f"{request.receipt_ref}:removed", "model-route-remove", "passed", receipt)


def lambda_step(client, function_name: str) -> Step:  # pragma: no cover - AWS wiring, the live check
    """One synchronous task-Lambda step; a function error is raised with the Lambda's payload verbatim."""
    def call(step: str, payload: Mapping[str, Any]) -> dict:
        response = client.invoke(FunctionName=function_name, Payload=json.dumps({"step": step, **payload}).encode())
        body = response["Payload"].read().decode()
        if response.get("FunctionError"):
            raise RuntimeError(f"{function_name} {step}: {body}")
        return json.loads(body)
    return call


def model_route_service_from_environment(state, policies, environ=None) -> ModelRouteService:  # pragma: no cover
    """Unset task-function names leave the routes answering 503 (the provisioning_from_environment rule)."""
    environ = os.environ if environ is None else environ
    names = environ.get("AIGP_PROVISIONING_TASK_FUNCTION"), environ.get("AIGP_HOOKUP_TASK_FUNCTION")
    if not all(names) or not environ.get("AIGP_HOOKUP_APPROVAL_TABLE"):
        return ModelRouteService(state, policies=policies, provisioning=None, hookup=None)
    import boto3

    from agentic_harness.shared.aws import sdk_config

    client = boto3.client("lambda", region_name=environ["AWS_REGION"],
                          config=sdk_config(connect_timeout=2, read_timeout=30, total_max_attempts=1))
    from aigp_console_api.onboarding.hookup_flow import ApprovalTable

    table = boto3.resource("dynamodb", region_name=environ["AWS_REGION"]).Table(environ["AIGP_HOOKUP_APPROVAL_TABLE"])
    return ModelRouteService(state, policies=policies, provisioning=lambda_step(client, names[0]),
                             hookup=lambda_step(client, names[1]), approvals=ApprovalTable(table))


def model_route_router(authorize_scope, service: ModelRouteService) -> APIRouter:
    """Routes that add and remove model routes."""
    router = APIRouter(tags=["Model routes"])

    @router.post("/v1/control/use-cases/{use_case_id}/models", response_model=ModelRouteResult)
    def add_model(use_case_id: str, request: AddModel, principal: Principal):
        authorize_scope(principal, "control:activate", request.scope_ref)
        return service.add(use_case_id, request, principal.identity.subject_key)

    @router.post("/v1/control/use-cases/{use_case_id}/models/remove", response_model=ModelRouteResult)
    def remove_model(use_case_id: str, request: RemoveModel, principal: Principal):
        added = service.receipt(request.receipt_ref)
        authorize_scope(principal, "control:activate", added.attributes["scope_ref"])
        return service.remove(use_case_id, request, principal.identity.subject_key)

    return router


__all__ = ["AddModel", "ModelRouteResult", "ModelRouteService", "RemoveModel", "model_route_router",
           "model_route_service_from_environment"]
