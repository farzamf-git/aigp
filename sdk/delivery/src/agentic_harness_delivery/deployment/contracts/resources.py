"""Immutable resource inventory supplied by a consuming application."""

from __future__ import annotations

import re
from collections.abc import Mapping
from dataclasses import dataclass
from enum import StrEnum

from agentic_harness_delivery.deployment.contracts.json_values import (
    FrozenJsonValue,
    freeze_json_object,
)

_ID = re.compile(r"^[a-z][a-z0-9_.:-]{0,127}$")


class ResourceKind(StrEnum):
    """Resource families understood by the reusable AWS cleanup adapters."""

    CLOUDFORMATION_STACK = "cloudformation_stack"
    ECR_REPOSITORY = "ecr_repository"
    SIGNING_PROFILE = "signing_profile"
    CODEBUILD_PROJECT = "codebuild_project"
    CODEBUILD_REPORT_GROUP = "codebuild_report_group"
    LAMBDA_FUNCTION = "lambda_function"
    S3_BUCKET = "s3_bucket"
    SQS_QUEUE = "sqs_queue"
    DYNAMODB_TABLE = "dynamodb_table"
    SECRET = "secret"
    AGENTCORE_MEMORY = "agentcore_memory"
    AGENTCORE_GATEWAY = "agentcore_gateway"
    AGENTCORE_REGISTRY = "agentcore_registry"
    AGENTCORE_RUNTIME = "agentcore_runtime"
    AGENTCORE_CAPACITY_PROVIDER = "agentcore_capacity_provider"
    AGENTCORE_POLICY_ENGINE = "agentcore_policy_engine"
    AGENTCORE_ONLINE_EVALUATION_CONFIG = "agentcore_online_evaluation_config"
    AGENTCORE_EVALUATOR = "agentcore_evaluator"
    AGENTCORE_CONFIGURATION_BUNDLE = "agentcore_configuration_bundle"
    AGENTCORE_WORKLOAD_IDENTITY = "agentcore_workload_identity"
    AGENTCORE_API_KEY_CREDENTIAL_PROVIDER = "agentcore_api_key_credential_provider"
    AGENTCORE_OAUTH2_CREDENTIAL_PROVIDER = "agentcore_oauth2_credential_provider"
    ELASTICACHE_REPLICATION_GROUP = "elasticache_replication_group"
    CLOUDWATCH_ALARMS = "cloudwatch_alarms"
    CLOUDWATCH_DASHBOARD = "cloudwatch_dashboard"
    CLOUDWATCH_LOG_GROUP = "cloudwatch_log_group"
    CLOUDWATCH_LOG_PREFIX = "cloudwatch_log_prefix"
    IAM_ROLE = "iam_role"
    KMS_KEY = "kms_key"
    CUSTOM = "custom"


@dataclass(frozen=True, slots=True)
class ResourceRef:
    """One exact application-owned resource and its lifecycle relationships."""

    resource_id: str
    kind: ResourceKind
    name: str
    region: str
    depends_on: tuple[str, ...] = ()
    retain_on_soft: bool = False
    requires_drain: bool = False
    config_ref: str | None = None
    metadata: Mapping[str, FrozenJsonValue] = freeze_json_object({})

    def __post_init__(self) -> None:
        if not _ID.fullmatch(self.resource_id):
            raise ValueError("resource_id must be a portable lowercase identifier")
        if not self.name.strip():
            raise ValueError("resource name must not be empty")
        if not self.region.strip():
            raise ValueError("resource region must not be empty")
        if self.resource_id in self.depends_on:
            raise ValueError("a resource cannot depend on itself")
        if len(self.depends_on) != len(set(self.depends_on)):
            raise ValueError("resource dependencies must be unique")
        if self.config_ref is not None and not self.config_ref.strip():
            raise ValueError("config_ref must not be blank")
        object.__setattr__(
            self,
            "metadata",
            freeze_json_object(self.metadata, path=f"resource[{self.resource_id}].metadata"),
        )
        requirements = self.metadata.get("required_preflight_checks", ())
        if not isinstance(requirements, tuple) or any(
            not isinstance(item, str) or not _ID.fullmatch(item) for item in requirements
        ):
            raise ValueError("required_preflight_checks must contain portable check identifiers")
        if self.kind is ResourceKind.AGENTCORE_RUNTIME:
            current = str(self.metadata.get("current_platform_version", ""))
            desired = str(self.metadata.get("desired_platform_version", ""))
            strategy = str(self.metadata.get("platform_transition_strategy", ""))
            supported_strategies = {
                "same_runtime_versioned_update",
                "separate_runtime_blue_green",
            }
            if current and desired and current != desired and strategy not in supported_strategies:
                raise ValueError(
                    "AgentCore Runtime platform transitions require an explicit "
                    "same-runtime versioned-update or separate-runtime blue/green strategy"
                )
            if (
                strategy == "same_runtime_versioned_update"
                and bool(self.metadata.get("default_endpoint_serves_traffic"))
                and not bool(self.metadata.get("acknowledge_default_auto_move"))
            ):
                raise ValueError(
                    "same-runtime update must acknowledge that DEFAULT moves automatically"
                )
            if strategy == "separate_runtime_blue_green" and not tuple(
                self.metadata.get("routing_target_refs", ())
            ):
                raise ValueError(
                    "separate-runtime blue/green requires Gateway/Registry routing targets"
                )
            compute_type = str(self.metadata.get("compute_type", "MICROVM"))
            capacity_provider_id = str(self.metadata.get("capacity_provider_id", ""))
            if compute_type not in {"MICROVM", "INSTANCES"}:
                raise ValueError("AgentCore Runtime compute type must be MICROVM or INSTANCES")
            if compute_type == "INSTANCES" and not capacity_provider_id:
                raise ValueError("AgentCore Runtime Instances requires a capacity provider")
            if compute_type != "INSTANCES" and capacity_provider_id:
                raise ValueError("microVM AgentCore Runtime cannot reference a capacity provider")
            if compute_type == "INSTANCES":
                if not re.fullmatch(
                    r"[a-zA-Z][a-zA-Z0-9_]{0,47}-[a-zA-Z0-9]{10}", capacity_provider_id
                ):
                    raise ValueError(
                        "AgentCore Runtime Instances requires an exact capacity provider ID"
                    )
                idle = self.metadata.get("idle_runtime_session_timeout_seconds")
                lifetime = self.metadata.get("max_lifetime_seconds")
                if (
                    type(idle) is not int
                    or type(lifetime) is not int
                    or not 60 <= idle <= lifetime <= 1_209_600
                ):
                    raise ValueError(
                        "AgentCore Runtime Instances requires explicit bounded lifecycle fields"
                    )
                object.__setattr__(
                    self,
                    "metadata",
                    freeze_json_object(
                        {
                            **self.metadata,
                            "required_preflight_checks": tuple(
                                dict.fromkeys((*requirements, "agentcore.runtime.capacity"))
                            ),
                        }
                    ),
                )


@dataclass(frozen=True, slots=True)
class ResourceInventory:
    """Application-owned inventory consumed by lifecycle planners."""

    application_id: str
    resources: tuple[ResourceRef, ...]

    def __post_init__(self) -> None:
        if not _ID.fullmatch(self.application_id):
            raise ValueError("application_id must be a portable lowercase identifier")
        ids = tuple(resource.resource_id for resource in self.resources)
        if len(ids) != len(set(ids)):
            raise ValueError("resource inventory ids must be unique")

    def by_id(self) -> dict[str, ResourceRef]:
        """Return a fresh exact-id index."""
        return {resource.resource_id: resource for resource in self.resources}

    @property
    def resource_ids(self) -> tuple[str, ...]:
        """Return the exact immutable resource scope."""
        return tuple(resource.resource_id for resource in self.resources)
