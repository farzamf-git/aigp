"""Immutable AgentCore Runtime deployment and replacement contracts."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum


class RuntimePlatformVersion(StrEnum):
    """AgentCore Runtime container-platform contract."""

    V1 = "V1"
    V2 = "V2"


class RuntimeComputeType(StrEnum):
    """AgentCore Runtime compute placement."""

    MICROVM = "MICROVM"
    INSTANCES = "INSTANCES"


class RuntimeTrafficBoundary(StrEnum):
    """How serving traffic is isolated from a Runtime platform update."""

    DEFAULT_ENDPOINT = "DEFAULT_ENDPOINT"
    NAMED_ENDPOINT = "NAMED_ENDPOINT"
    GATEWAY_REGISTRY_TARGETS = "GATEWAY_REGISTRY_TARGETS"


@dataclass(frozen=True, slots=True)
class RuntimeDeploymentProfile:
    """Optional native Runtime profile selected by the consuming application."""

    platform_version: RuntimePlatformVersion
    compute_type: RuntimeComputeType = RuntimeComputeType.MICROVM
    capacity_provider_id: str | None = None

    def __post_init__(self) -> None:
        if self.compute_type is RuntimeComputeType.INSTANCES:
            if not self.capacity_provider_id or not self.capacity_provider_id.strip():
                raise ValueError("Runtime Instances requires an explicit capacity_provider_id")
        elif self.capacity_provider_id is not None:
            raise ValueError("microVM Runtime profiles must not reference a capacity provider")


@dataclass(frozen=True, slots=True)
class RuntimeVersionUpdate:
    """Same-Runtime update that creates an immutable version.

    AWS automatically moves ``DEFAULT`` to the new version. A production plan
    therefore has to acknowledge direct DEFAULT exposure or keep serving
    traffic on a named endpoint that is promoted only after validation.
    """

    runtime_id: str
    current_platform_version: RuntimePlatformVersion
    desired_platform_version: RuntimePlatformVersion
    traffic_boundary: RuntimeTrafficBoundary
    current_runtime_version: str
    named_endpoint: str | None = None
    acknowledge_default_auto_move: bool = False
    default_endpoint_has_no_serving_traffic: bool = False
    steps: tuple[str, ...] = (
        "update_runtime_creates_immutable_version",
        "default_endpoint_moves_automatically",
        "wait_new_version_health_ready",
        "validate_new_version_protocol",
        "promote_named_endpoint_if_selected",
        "verify_serving_boundary",
        "rollback_named_endpoint_to_previous_version_if_needed",
    )

    def __post_init__(self) -> None:
        if not self.runtime_id.strip():
            raise ValueError("runtime_id must not be empty")
        if not self.current_runtime_version.strip():
            raise ValueError("current_runtime_version must not be empty")
        if self.current_platform_version == self.desired_platform_version:
            raise ValueError("platform update requires a version change")
        if self.traffic_boundary is RuntimeTrafficBoundary.DEFAULT_ENDPOINT:
            if not self.acknowledge_default_auto_move:
                raise ValueError("DEFAULT moves automatically; explicitly acknowledge serving risk")
            if self.named_endpoint is not None:
                raise ValueError("DEFAULT traffic plans must not claim named-endpoint control")
        elif self.traffic_boundary is RuntimeTrafficBoundary.NAMED_ENDPOINT:
            if not self.named_endpoint or not self.named_endpoint.strip():
                raise ValueError("named-endpoint traffic requires an explicit endpoint")
            if not self.default_endpoint_has_no_serving_traffic:
                raise ValueError(
                    "named-endpoint control requires proof that DEFAULT serves no traffic"
                )
        else:
            raise ValueError(
                "same-Runtime updates support DEFAULT or named-endpoint traffic; "
                "use RuntimeBlueGreenReplacement for external target switching"
            )


@dataclass(frozen=True, slots=True)
class RuntimeBlueGreenReplacement:
    """Separate-Runtime blue/green contract using external target switching."""

    current_runtime_id: str
    replacement_runtime_id: str
    current_platform_version: RuntimePlatformVersion
    desired_platform_version: RuntimePlatformVersion
    rollback_runtime_id: str
    routing_target_refs: tuple[str, ...]
    steps: tuple[str, ...] = (
        "create_replacement",
        "wait_replacement_health_ready",
        "validate_replacement_protocol",
        "register_replacement_target",
        "switch_gateway_registry_routing_targets",
        "verify_external_routing_target",
        "retain_old_runtime_for_rollback",
        "withdraw_old_routing",
        "drain_old_sessions",
        "wait_old_in_flight_zero",
        "delete_old_endpoints",
        "delete_old_runtime_versions",
        "delete_old_runtime",
        "wait_network_dependencies_released",
    )

    def __post_init__(self) -> None:
        for label, value in (
            ("current_runtime_id", self.current_runtime_id),
            ("replacement_runtime_id", self.replacement_runtime_id),
            ("rollback_runtime_id", self.rollback_runtime_id),
        ):
            if not value.strip():
                raise ValueError(f"{label} must not be empty")
        if self.current_runtime_id == self.replacement_runtime_id:
            raise ValueError("separate-Runtime blue/green requires distinct runtimes")
        if self.current_platform_version == self.desired_platform_version:
            raise ValueError("blue/green platform replacement requires a version change")
        if self.rollback_runtime_id != self.current_runtime_id:
            raise ValueError("rollback must remain bound to the current runtime")
        if not self.routing_target_refs or any(
            not target.strip() for target in self.routing_target_refs
        ):
            raise ValueError(
                "separate-Runtime blue/green requires Gateway/Registry routing targets"
            )
