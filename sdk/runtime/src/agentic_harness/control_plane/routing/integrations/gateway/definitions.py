"""Typed definition projections connecting route plans to AgentCore Gateway."""

from __future__ import annotations

from agentic_harness.control_plane.gateway import (
    InferenceTargetDefinition,
    InvocationPolicy,
    TargetAuthentication,
    TargetAuthorizationMode,
    TargetCredentialPolicy,
    TargetIdentityPolicy,
)
from agentic_harness.control_plane.routing.errors import RoutePlanValidationError
from agentic_harness.control_plane.routing.plans.models import (
    RouteInvocationMode,
    RouteProvider,
    RouteTarget,
)
from agentic_harness.governance.policies import GatewayGovernanceBinding
from agentic_harness.shared.contracts import ComponentContract, ContractKind, InferenceEndpoint


def route_targets_from_config(
    configured_targets,
    *,
    request_model_id: str,
    default_region: str,
) -> tuple[RouteTarget, ...]:
    """Normalize config-model/look-alike targets into immutable route targets."""

    result: list[RouteTarget] = []
    for configured in configured_targets:
        if not getattr(configured, "enabled", True):
            continue
        model_id = (
            request_model_id
            if getattr(configured, "use_request_model", False)
            else getattr(configured, "model_id", None)
        )
        if not model_id:
            raise RoutePlanValidationError(
                f"routing target {configured.name!r} did not resolve a model id"
            )
        result.append(
            RouteTarget(
                name=configured.name,
                provider=RouteProvider(configured.provider),
                invocation_mode=RouteInvocationMode(configured.invocation_mode),
                endpoint=configured.endpoint or InferenceEndpoint.AGENTCORE_GATEWAY,
                api=configured.api,
                model_id=model_id,
                region=configured.region or default_region,
                gateway_target_ref=configured.gateway_target_ref,
                registry_record=configured.registry_record,
                contract_ref=configured.contract_ref,
                prompt_ref=configured.prompt_ref,
                guardrail_ref=configured.guardrail_ref,
                cost_profile_ref=getattr(configured, "cost_profile_ref", None),
                credential_authentication=configured.credential_authentication,
                credential_provider_ref=configured.credential_provider_ref,
                credential_scopes=tuple(configured.credential_scopes),
                credential_oauth_flow=getattr(configured, "credential_oauth_flow", None),
                audience=getattr(configured, "credential_audience", None),
                credential_allowed_workload_arns=tuple(
                    getattr(configured, "credential_allowed_workload_arns", ())
                ),
                credential_consent_required=getattr(
                    configured,
                    "credential_consent_required",
                    False,
                ),
                workload_identity_ref=configured.workload_identity_ref,
                cedar_policy_refs=tuple(configured.cedar_policy_refs),
                rate_limit_refs=tuple(configured.rate_limit_refs),
                complexity_tiers=tuple(getattr(configured, "complexity_tiers", ())),
                timeout_seconds=configured.timeout_seconds,
            )
        )
    return tuple(result)


def split_versioned_ref(reference: str, *, prefix: str = "") -> tuple[str, str]:
    """Split ``name@version`` after an optional reference prefix."""

    value = reference.removeprefix(prefix)
    if "@" not in value:
        raise RoutePlanValidationError(f"versioned reference required: {reference!r}")
    name, version = value.rsplit("@", 1)
    if not name or not version:
        raise RoutePlanValidationError(f"invalid versioned reference: {reference!r}")
    return name, version


def gateway_inference_definition(
    target: RouteTarget,
    *,
    contract_source: str = "agent",
) -> InferenceTargetDefinition:
    """Map one governed route target to its exact Gateway target definition."""

    if not target.gateway_target_ref or not target.contract_ref:
        raise RoutePlanValidationError(
            f"target {target.name!r} requires Gateway and contract references"
        )
    gateway_name, definition_version = split_versioned_ref(
        target.gateway_target_ref,
        prefix="gateway-target:",
    )
    contract_name, contract_version = split_versioned_ref(target.contract_ref)
    contract = ComponentContract(
        name=contract_name,
        version=contract_version,
        kind=ContractKind.AGENT_TO_MODEL,
        source=contract_source,
        target=target.name,
        input_schema_ref=f"agentic.inference.{target.api.value}.request@v1",
        output_schema_ref=f"agentic.inference.{target.api.value}.response@v1",
        description="Governed model invocation through AgentCore Gateway",
    )
    definition = InferenceTargetDefinition(
        name=gateway_name,
        definition_version=definition_version,
        model_id=target.model_id,
        contract=contract,
        identity=TargetIdentityPolicy(
            authorization_mode=TargetAuthorizationMode.APPLICATION_PREFLIGHT_AND_AGENTCORE,
            action="gateway:inference/invoke",
            resource_type="Model",
            require_identity=True,
            propagate_job_identity=True,
        ),
        credentials=TargetCredentialPolicy(
            authentication=TargetAuthentication(target.credential_authentication),
            credential_provider_ref=target.credential_provider_ref,
            scopes=target.credential_scopes,
            oauth_flow=target.credential_oauth_flow,
            audience=target.audience,
            allowed_workload_arns=target.credential_allowed_workload_arns,
            consent_required=target.credential_consent_required,
        ),
        invocation=InvocationPolicy(
            timeout_seconds=target.timeout_seconds,
            side_effecting=False,
            idempotent=False,
        ),
        governance=GatewayGovernanceBinding(
            cedar_policy_refs=target.cedar_policy_refs,
            rate_limit_refs=target.rate_limit_refs,
        ),
        attributes={
            "route_target_ref": target.ref,
            "registry_record": target.registry_record or "",
            "prompt_ref": target.prompt_ref or "",
            "guardrail_ref": target.guardrail_ref or "",
            "cost_profile_ref": target.cost_profile_ref or "",
            "credential_provider_ref": target.credential_provider_ref or "",
            "workload_identity_ref": target.workload_identity_ref or "",
            "cedar_policy_refs": target.cedar_policy_refs,
            "rate_limit_refs": target.rate_limit_refs,
            "complexity_tiers": target.complexity_tiers,
            "region": target.region,
            "endpoint": target.endpoint.value,
            "api": target.api.value,
        },
    )
    if definition.ref != target.gateway_target_ref or contract.ref != target.contract_ref:
        raise RoutePlanValidationError(
            f"target {target.name!r} references do not match their definitions"
        )
    return definition
