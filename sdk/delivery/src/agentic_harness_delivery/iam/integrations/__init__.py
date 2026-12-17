"""Optional adapters connecting IAM to peer AIGP capabilities."""

from agentic_harness_delivery.iam.integrations.agentcore_harness import (
    AGENTCORE_HARNESS_CLOUDTRAIL_RESOURCE_TYPE,
    AgentCoreHarnessCallerRequirements,
    agentcore_harness_caller_requirements,
    agentcore_harness_execution_role,
    agentcore_runtime_network_guardrails,
)
from agentic_harness_delivery.iam.integrations.config import profile_from_mapping
from agentic_harness_delivery.iam.integrations.deployment import (
    DeploymentConsoleReporter,
    IamReporter,
    NullIamReporter,
)
from agentic_harness_delivery.iam.integrations.identity import (
    IdentitySessionEvidence,
    assume_role_request_from_identity,
    simulation_context_from_identity,
)
from agentic_harness_delivery.iam.integrations.observability import (
    ConditionRequirement,
    ObservabilityAccessPlan,
    ObservabilityRolePurpose,
    ObservabilityRoleRequirement,
    PolicyStatementRequirement,
    WorkloadEvidenceRequirement,
    audit_role_requirement,
    emit_role_requirement,
    monitoring_materializer_role_requirement,
    query_role_requirement,
    unmask_role_requirement,
)
from agentic_harness_delivery.iam.integrations.policies import (
    IamValidationHook,
    agentcore_policy_management_role,
    apply_validation_hooks,
)

__all__ = [
    "AGENTCORE_HARNESS_CLOUDTRAIL_RESOURCE_TYPE",
    "AgentCoreHarnessCallerRequirements",
    "DeploymentConsoleReporter",
    "IamReporter",
    "IamValidationHook",
    "IdentitySessionEvidence",
    "NullIamReporter",
    "ConditionRequirement",
    "ObservabilityAccessPlan",
    "ObservabilityRolePurpose",
    "ObservabilityRoleRequirement",
    "PolicyStatementRequirement",
    "WorkloadEvidenceRequirement",
    "apply_validation_hooks",
    "agentcore_policy_management_role",
    "agentcore_harness_caller_requirements",
    "agentcore_harness_execution_role",
    "agentcore_runtime_network_guardrails",
    "assume_role_request_from_identity",
    "audit_role_requirement",
    "emit_role_requirement",
    "monitoring_materializer_role_requirement",
    "profile_from_mapping",
    "query_role_requirement",
    "simulation_context_from_identity",
    "unmask_role_requirement",
]
