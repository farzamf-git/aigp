"""Typed Registry projections for governed route targets."""

from __future__ import annotations

from agentic_harness.control_plane.registry import (
    ModelTargetManifest,
    RegistrationRequirements,
    RegistryRecord,
    RegistryRecordKind,
)
from agentic_harness.control_plane.routing.errors import RoutePlanValidationError
from agentic_harness.control_plane.routing.integrations.gateway.definitions import (
    gateway_inference_definition,
)
from agentic_harness.control_plane.routing.plans.models import RouteTarget


def model_target_manifest(
    target: RouteTarget,
    *,
    requirements: RegistrationRequirements | None = None,
    tags: dict[str, str] | None = None,
    description: str | None = None,
) -> ModelTargetManifest:
    """Project one route target into the Registry's typed admission model."""

    definition = gateway_inference_definition(target)
    if not target.registry_record:
        raise RoutePlanValidationError(f"target {target.name!r} requires a Registry record")
    return ModelTargetManifest(
        name=target.registry_record,
        description=description or "Governed AgentCore Gateway inference target",
        version=definition.definition_version,
        tags=dict(tags or {}),
        requirements=requirements or RegistrationRequirements(),
        payload={
            "routeTargetRef": target.ref,
            "region": target.region,
            "credentialAuthentication": target.credential_authentication,
            "credentialProviderRef": target.credential_provider_ref,
            "workloadIdentityRef": target.workload_identity_ref,
            "cedarPolicyRefs": list(target.cedar_policy_refs),
            "rateLimitRefs": list(target.rate_limit_refs),
            "costProfileRef": target.cost_profile_ref,
            "complexityTiers": list(target.complexity_tiers),
        },
        model_id=target.model_id,
        gateway_target_ref=definition.ref,
        contract_ref=definition.contract.ref,
        prompt_ref=target.prompt_ref,
        guardrail_ref=target.guardrail_ref,
    )


def registry_records_for_target(target: RouteTarget) -> tuple[RegistryRecord, ...]:
    """Return legacy records for consumers migrating to typed admission."""

    manifest = model_target_manifest(target)
    definition = gateway_inference_definition(target)
    records = [
        RegistryRecord(
            kind=RegistryRecordKind.CUSTOM,
            name=manifest.name,
            ref=definition.ref,
            version=manifest.version,
            description=manifest.description,
            agentcore_backed=True,
            attributes=dict(manifest.payload),
        ),
        RegistryRecord(
            kind=RegistryRecordKind.CONTRACT,
            name=definition.contract.ref,
            ref=definition.contract.ref,
            version=definition.contract.version,
        ),
    ]
    if target.prompt_ref:
        records.append(
            RegistryRecord(
                kind=RegistryRecordKind.PROMPT,
                name=target.prompt_ref,
                ref=target.prompt_ref,
            )
        )
    if target.guardrail_ref:
        records.append(
            RegistryRecord(
                kind=RegistryRecordKind.GUARDRAIL,
                name=target.guardrail_ref,
                ref=target.guardrail_ref,
            )
        )
    return tuple(records)
