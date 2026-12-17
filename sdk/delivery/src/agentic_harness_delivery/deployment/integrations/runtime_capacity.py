"""Read-only selected-capacity checks composed into deployment checkpoints."""

from __future__ import annotations

import re
from collections.abc import Callable, Mapping
from dataclasses import dataclass
from datetime import UTC, datetime
from typing import Any

from agentic_harness_delivery.deployment.console import StepError
from agentic_harness_delivery.deployment.contracts import LifecycleAction, PlanStep, ResourceKind
from agentic_harness_delivery.deployment.integrations.ports import AuthorizationContext

_CAPACITY_ARN = re.compile(
    r"^arn:aws(?:-[^:]+)?:bedrock-agentcore:([^:]+):([0-9]{12}):capacity-provider/(.+)$"
)


@dataclass(frozen=True, slots=True)
class RuntimeCapacityEvidence:
    """Exact read evidence; an injected test client is not live certification."""

    resource_ref: str
    capacity_provider_arn: str
    region: str
    runtime_max_lifetime_seconds: int
    capacity_max_lifetime_seconds: int
    observed_at: datetime
    provider_request_id: str | None
    provider_invoked: bool


class AgentCoreRuntimeCapacityPreflight:
    """Validate fresh Instances capacity before each deployment mutation.

    Clients are explicitly scoped by Region. The adapter never creates, changes,
    or deletes a capacity provider, and reads only the selected provider ID.
    """

    check_ids = frozenset({"agentcore.runtime.capacity"})

    def __init__(
        self,
        clients: Mapping[str, Any],
        *,
        evidence_sink: Callable[[RuntimeCapacityEvidence], None],
        provider_invoked: bool = True,
        clock: Callable[[], datetime] = lambda: datetime.now(UTC),
    ) -> None:
        self._clients = dict(clients)
        self._evidence_sink = evidence_sink
        self._provider_invoked = provider_invoked
        self._clock = clock

    def check(self, step: PlanStep, context: AuthorizationContext) -> None:
        resource = step.resource
        if (
            resource.kind is not ResourceKind.AGENTCORE_RUNTIME
            or resource.metadata.get("compute_type") != "INSTANCES"
            or step.action
            not in {LifecycleAction.DEPLOY, LifecycleAction.RECONCILE, LifecycleAction.ROLLBACK}
        ):
            return
        client = self._clients.get(resource.region)
        configured_region = getattr(getattr(client, "meta", None), "region_name", resource.region)
        if client is None or configured_region != resource.region:
            raise StepError(
                "selected capacity provider Region has no matching read client",
                "compose a control client for the resource's exact Region",
            )
        provider_id = resource.metadata["capacity_provider_id"]
        try:
            response = client.get_capacity_provider(capacityProviderId=provider_id)
        except Exception as exc:
            raise StepError(
                "selected capacity provider could not be read",
                "verify the provider reference and least-privilege read access",
            ) from exc
        arn = response.get("capacityProviderArn", "")
        match = _CAPACITY_ARN.fullmatch(arn) if isinstance(arn, str) else None
        if (
            response.get("capacityProviderId") != provider_id
            or match is None
            or match.group(1) != resource.region
            or match.group(2) != context.account_id
            or match.group(3) != provider_id
            or (
                resource.metadata.get("capacity_provider_arn") is not None
                and resource.metadata["capacity_provider_arn"] != arn
            )
            or response.get("status") != "READY"
        ):
            raise StepError(
                "selected capacity provider does not match a ready reviewed scope",
                "refresh the exact capacity provider and deployment target",
            )
        try:
            maximum = (
                response.get("computeConfiguration", {})
                .get("ec2Configuration", {})
                .get("lifecycleConfiguration", {})
                .get("maxLifetime")
            )
        except AttributeError as exc:
            raise StepError(
                "selected capacity provider returned invalid lifecycle evidence",
                "refresh the selected provider's lifecycle configuration",
            ) from exc
        runtime_maximum = resource.metadata["max_lifetime_seconds"]
        if type(maximum) is not int or not 60 <= maximum <= 1_209_600 or runtime_maximum > maximum:
            raise StepError(
                "Runtime lifetime exceeds or lacks selected capacity provider evidence",
                "reduce Runtime lifetime or review a capacity provider with sufficient lifetime",
            )
        self._evidence_sink(
            RuntimeCapacityEvidence(
                resource_ref=resource.resource_id,
                capacity_provider_arn=arn,
                region=resource.region,
                runtime_max_lifetime_seconds=runtime_maximum,
                capacity_max_lifetime_seconds=maximum,
                observed_at=self._clock(),
                provider_request_id=response.get("ResponseMetadata", {}).get("RequestId"),
                provider_invoked=self._provider_invoked,
            )
        )


__all__ = ["AgentCoreRuntimeCapacityPreflight", "RuntimeCapacityEvidence"]
