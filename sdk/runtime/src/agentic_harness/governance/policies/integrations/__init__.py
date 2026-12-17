"""Typed integration seams for compatible AIGP modules."""

from agentic_harness.governance.policies.integrations.contracts import validate_governance_binding
from agentic_harness.governance.policies.integrations.gateway import (
    GatewayPolicyAssociation,
    GatewayPolicyAssociationMode,
    policy_session_headers,
)
from agentic_harness.governance.policies.integrations.identity import (
    IdentityTrafficDimensions,
    cedar_principal_type,
)
from agentic_harness.governance.policies.integrations.observability import (
    NATIVE_TEMPORAL_METRIC_NAME,
    NATIVE_TEMPORAL_METRIC_NAMESPACE,
    NATIVE_TEMPORAL_SPAN_ATTRIBUTES,
    policy_result_attributes,
)
from agentic_harness.governance.policies.integrations.orchestration import (
    temporal_history_projector,
)
from agentic_harness.governance.policies.integrations.registry import registry_policy_metadata
from agentic_harness.governance.policies.integrations.routing import RouteGovernanceContext

__all__ = [
    "GatewayPolicyAssociation",
    "GatewayPolicyAssociationMode",
    "IdentityTrafficDimensions",
    "NATIVE_TEMPORAL_METRIC_NAME",
    "NATIVE_TEMPORAL_METRIC_NAMESPACE",
    "NATIVE_TEMPORAL_SPAN_ATTRIBUTES",
    "RouteGovernanceContext",
    "cedar_principal_type",
    "policy_result_attributes",
    "policy_session_headers",
    "registry_policy_metadata",
    "temporal_history_projector",
    "validate_governance_binding",
]
