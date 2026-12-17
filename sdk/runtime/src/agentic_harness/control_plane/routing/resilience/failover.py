"""Cross-target failover classification, separate from same-target retries."""

from __future__ import annotations

from dataclasses import dataclass, field
from enum import StrEnum


class FailureDisposition(StrEnum):
    """Whether a completed target failure may advance to another target."""

    FAILOVER = "failover"
    TERMINAL = "terminal"


_TERMINAL_NAMES = frozenset(
    {
        "AccessDeniedException",
        "AgentCoreRegistryError",
        "AuditWriteError",
        "AuthenticationError",
        "AuthorizationDenied",
        "ContextLeakageError",
        "ContractValidationError",
        "GatewayContractError",
        "GatewayAuthorizationError",
        # AgentCore TPM/RPM limits may be scoped to a user, agent, or target.
        # Without an explicit scope signal, failing over could bypass governance.
        "GatewayThrottledError",
        "GuardrailViolation",
        "GuardrailIntervention",
        "IdentityError",
        "IdentityConfigurationError",
        "InputGuardrailViolation",
        "PermissionError",
        "PolicyDenied",
        "PropagationError",
        "ResourceNotFoundException",
        "RoutePlanValidationError",
        "ValidationError",
        "ValidationException",
    }
)


@dataclass(frozen=True)
class FailoverPolicy:
    """Classify terminal governance failures versus provider failures.

    Unknown provider/transport failures remain failover-eligible, but the engine
    wraps them in ``TargetInvocationError`` so callers never lose which target
    failed. Identity, policy, contract, guardrail, and invalid-resource failures
    are terminal because another model must not bypass the denied decision.
    """

    terminal_names: frozenset[str] = field(default_factory=lambda: _TERMINAL_NAMES)

    def classify(self, exc: Exception) -> FailureDisposition:
        names = {item.__name__ for item in type(exc).__mro__}
        if names & self.terminal_names:
            return FailureDisposition.TERMINAL
        return FailureDisposition.FAILOVER
