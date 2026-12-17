"""Public adapters to other capabilities and current-GA AWS services."""

from agentic_harness.governance.health.integrations.aws import (
    AgentCoreControlPlaneAdapter,
    AgentCoreRuntimeObservabilityAdapter,
    AgentCoreSessionQuotaResolution,
    ApplicationSignalsSloAdapter,
    AwsHealthEventAdapter,
    agentcore_service_capacity_signal,
    canary_run_signal,
    resolve_agentcore_active_session_quota,
    validate_agentcore_runtime_region,
)
from agentic_harness.governance.health.integrations.evidence import HealthEvidence
from agentic_harness.governance.health.integrations.observability import HealthObservabilityHook
from agentic_harness.governance.health.integrations.producer_signals import (
    cloudtrail_governance_signal,
    durable_signal,
    finops_advisory_signal,
)
from agentic_harness.governance.health.integrations.projections import (
    component_from_registry,
    component_from_route_target,
    evaluation_signal,
)
from agentic_harness.governance.health.integrations.specs import (
    HealthAlarmSpec,
    HealthAwsMaterializationSpec,
    HealthSloSpec,
    OamShareSpec,
    Route53FailoverSpec,
    SyntheticProbeSpec,
)

__all__ = [
    "AgentCoreControlPlaneAdapter",
    "AgentCoreRuntimeObservabilityAdapter",
    "AgentCoreSessionQuotaResolution",
    "ApplicationSignalsSloAdapter",
    "AwsHealthEventAdapter",
    "agentcore_service_capacity_signal",
    "HealthAlarmSpec",
    "HealthAwsMaterializationSpec",
    "HealthEvidence",
    "HealthObservabilityHook",
    "HealthSloSpec",
    "OamShareSpec",
    "Route53FailoverSpec",
    "SyntheticProbeSpec",
    "canary_run_signal",
    "cloudtrail_governance_signal",
    "component_from_registry",
    "component_from_route_target",
    "durable_signal",
    "evaluation_signal",
    "finops_advisory_signal",
    "resolve_agentcore_active_session_quota",
    "validate_agentcore_runtime_region",
]
