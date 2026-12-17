"""T10.12: the AWS writes of the Control model route, run by the task Lambdas that own them (no Console write).

``model_profile`` runs in the provisioning flow's task Lambda (ProvisioningTaskRole): CreateInferenceProfile copies
the system profile into an application profile tagged ``aigp:component = model-route`` on create, the tag the
Gateway role's T8.11 statement reaches. ``model_target`` runs in the hook-up flow's task Lambda (TaskRole, which
holds CreateGatewayTarget): a Gateway Inference target with GATEWAY_IAM_ROLE credentials naming that profile by ARN,
the kit's target shape (use-case-dedicated-services.yaml PrimaryModelTarget). The ``*_remove`` steps reverse each
from the receipt the Console route keeps. Every step, profile and target, runs only on the Console's create-only
approval of that step in the hook-up approval table (``ApprovalTable.put_model_route``), bound to the request and to
the approved record version, so a direct invoke of either task Lambda without one is refused (``ApprovalMissing``).
"""
from __future__ import annotations

import hashlib
from collections.abc import Mapping
from datetime import datetime
from typing import Any

from aigp_console_api.onboarding.hookup_flow import ApprovalMissing

MODEL_ROUTE_TAG = "model-route"


def route_suffix(use_case_id: str, system_profile_arn: str) -> str:
    """One stable short name per (use case, system profile): profile and target names stay in their AWS patterns."""
    return hashlib.sha256(f"{use_case_id}\n{system_profile_arn}".encode()).hexdigest()[:10]


def client_token(event: Mapping[str, Any], kind: str) -> str:
    """The idempotency token of one add (64 hex characters: both APIs' patterns, CreateGatewayTarget's 33 minimum)."""
    return hashlib.sha256(f"{kind}\n{event['use_case_id']}\n{event['system_profile_arn']}\n"
                          f"{event['attempt']}".encode()).hexdigest()


def profile_tags(use_case_id: str, environment: str) -> dict[str, str]:
    """The model-route profile tags, as np-inference-profiles.yaml sets them, plus the environment."""
    return {"aigp:system": "aigp", "aigp:component": MODEL_ROUTE_TAG, "aigp:use-case": use_case_id,
            "aigp:environment": environment, "aigp:managed-by": "control-model-route"}


def step_model_profile(event: Mapping[str, Any], deps) -> dict:
    """Create the use case's application inference profile from the system profile, once approved."""
    use_case_id = event["use_case_id"]
    record = deps.records.get(use_case_id)
    if record is None or record.status != "approved":
        raise ValueError(f"{use_case_id} has no approved record")
    require_route_approval(event, deps, "model_profile", record, system_profile_arn=event["system_profile_arn"],
                           attempt=event["attempt"])
    tags = profile_tags(use_case_id, deps.environment)
    response = deps.bedrock.create_inference_profile(
        inferenceProfileName=f"aigp-{deps.environment}-{use_case_id}-{route_suffix(use_case_id, event['system_profile_arn'])}",
        description=f"AIGP {use_case_id} model route", clientRequestToken=client_token(event, "profile"),
        modelSource={"copyFrom": event["system_profile_arn"]},
        tags=[{"key": key, "value": value} for key, value in sorted(tags.items())])
    return {"profile_arn": response["inferenceProfileArn"], "tags": tags}


def step_model_profile_remove(event: Mapping[str, Any], deps) -> dict:
    """Delete the application inference profile named in the receipt, once approved."""
    require_route_approval(event, deps, "model_profile_remove", deps.records.get(event["use_case_id"]),
                           profile_arn=event["profile_arn"])
    deps.bedrock.delete_inference_profile(inferenceProfileIdentifier=event["profile_arn"])
    return {"removed": event["profile_arn"]}


def target_request(gateway_id: str, region: str, event: Mapping[str, Any]) -> dict:
    """Return the CreateGatewayTarget request for the use case's Gateway Inference target."""
    return {"gatewayIdentifier": gateway_id,
            "name": f"{event['use_case_id']}-model-{route_suffix(event['use_case_id'], event['system_profile_arn'])}",
            "description": f"{event['use_case_id']} model route through the Gateway inference target (T10.12).",
            "clientToken": client_token(event, "target"),
            "credentialProviderConfigurations": [{"credentialProviderType": "GATEWAY_IAM_ROLE"}],
            "targetConfiguration": {"inference": {"provider": {
                "endpoint": f"https://bedrock-runtime.{region}.amazonaws.com",
                "operations": [{"path": "/model/{model}/invoke", "models": [{"model": event["profile_arn"]}]}]}}}}


def require_route_approval(event: Mapping[str, Any], deps, step: str, record: Any, **bound: Any) -> None:
    """Refuse unless the Console approved this exact step: same use case, ref and values, the approved record
    (``record``, the step's current head or None) still at the version the approval names, and inside its window.
    No approval table or record read grants nothing."""
    use_case_id, ref = event["use_case_id"], event.get("receipt_ref", "")
    approval = deps.approvals.model_route(use_case_id, ref) if getattr(deps, "approvals", None) else None
    if approval is None or approval.get("step") != step:
        raise ApprovalMissing(f"no Control approval {ref!r} for {step} of {use_case_id!r}")
    mismatched = {key: {"request": value, "approved": approval.get(key)} for key, value in bound.items()
                  if approval.get(key) != value}
    if mismatched:
        raise ApprovalMissing(f"{step} of {use_case_id!r} does not match the approval {ref!r}: {mismatched}")
    if deps.clock.now() > datetime.fromisoformat(approval["not_after"]):
        raise ApprovalMissing(f"the approval {ref!r} expired at {approval['not_after']}")
    if record is None or record.version != approval["record_version"]:
        raise ApprovalMissing(f"the approval {ref!r} names record version {approval['record_version']} of "
                              f"{use_case_id!r}; the approved record is {record.version if record else 'absent'}")


def _hookup_head(deps, use_case_id: str) -> Any:
    return next((item for item in deps.use_cases.records() if item.use_case.id == use_case_id), None)


def step_model_target(event: Mapping[str, Any], deps) -> dict:
    """Create the Gateway Inference target for the model route, once approved."""
    require_route_approval(event, deps, "model_target", _hookup_head(deps, event["use_case_id"]),
                           system_profile_arn=event["system_profile_arn"],
                           attempt=event["attempt"], profile_arn=event["profile_arn"])
    request = target_request(deps.gateway_id, deps.region, event)
    response = deps.gateway.create_gateway_target(**request)
    return {"target_id": response["targetId"], "target_name": request["name"], "gateway_arn": response["gatewayArn"]}


def step_model_target_remove(event: Mapping[str, Any], deps) -> dict:
    """Delete the Gateway Inference target named in the receipt, once approved."""
    require_route_approval(event, deps, "model_target_remove", _hookup_head(deps, event["use_case_id"]),
                           target_id=event["target_id"])
    deps.gateway.delete_gateway_target(gatewayIdentifier=deps.gateway_id, targetId=event["target_id"])
    return {"removed": event["target_id"]}


PROVISIONING_STEPS = {"model_profile": step_model_profile, "model_profile_remove": step_model_profile_remove}
HOOKUP_STEPS = {"model_target": step_model_target, "model_target_remove": step_model_target_remove}

__all__ = ["HOOKUP_STEPS", "MODEL_ROUTE_TAG", "PROVISIONING_STEPS", "profile_tags", "require_route_approval",
           "route_suffix", "target_request"]
