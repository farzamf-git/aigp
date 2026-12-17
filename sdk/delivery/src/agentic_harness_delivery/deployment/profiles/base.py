"""Lifecycle integration requirements."""

from __future__ import annotations

from dataclasses import dataclass

from agentic_harness_delivery.deployment.console import StepError
from agentic_harness_delivery.deployment.integrations import (
    ApprovalPort,
    ConfigReferencePort,
    EvidencePort,
    HealthDrainPort,
    IamLifecyclePort,
    LifecycleAuthorizer,
    TrafficDrainPort,
)
from agentic_harness_delivery.deployment.integrations.ports import is_null_port


@dataclass(frozen=True, slots=True)
class LifecycleProfile:
    """Select mandatory integration boundaries without importing their packages."""

    name: str
    require_authorization: bool
    require_evidence: bool
    require_health_drain: bool
    require_approval: bool
    require_config_resolution: bool
    require_iam_port: bool
    require_traffic_drain: bool
    require_authenticated_principal: bool
    require_review: bool = False

    def validate(
        self,
        *,
        authorizer: LifecycleAuthorizer,
        evidence: EvidencePort,
        health: HealthDrainPort,
        approval: ApprovalPort | None,
        config: ConfigReferencePort | None,
        iam: IamLifecyclePort | None = None,
        traffic: TrafficDrainPort | None = None,
    ) -> None:
        """Fail before provider access when mandatory production ports are absent."""
        if self.require_authorization and is_null_port(authorizer):
            raise StepError(
                f"profile '{self.name}' requires lifecycle authorization",
                "inject the Identity/Policies adapter before executing this plan",
            )
        if self.require_evidence and is_null_port(evidence):
            raise StepError(
                f"profile '{self.name}' requires lifecycle evidence",
                "inject the Observability evidence adapter before executing this plan",
            )
        if self.require_health_drain and is_null_port(health):
            raise StepError(
                f"profile '{self.name}' requires health drain integration",
                "inject the Health adapter before destructive execution",
            )
        if self.require_approval and approval is None:
            raise StepError(
                f"profile '{self.name}' requires immutable-plan approval",
                "inject the CD approval adapter and approve the plan digest",
            )
        if self.require_config_resolution and config is None:
            raise StepError(
                f"profile '{self.name}' requires generated config references",
                "inject the Config capability reference resolver before executing this plan",
            )
        if self.require_iam_port and iam is None:
            raise StepError(
                f"profile '{self.name}' requires IAM lifecycle integration",
                "inject the IAM capability lifecycle adapter before executing this plan",
            )
        if self.require_traffic_drain and (traffic is None or is_null_port(traffic)):
            raise StepError(
                f"profile '{self.name}' requires routing and durable drain integration",
                "inject the owner traffic-drain adapter before executing this plan",
            )
