"""Fail-closed execution policy for local certification probes."""

from __future__ import annotations

from dataclasses import dataclass

from agentic_harness_testing.contracts import ExecutionContext, ProbeDefinition, SideEffectClass


class ExecutionDeniedError(RuntimeError):
    """Raised when a probe is not authorized by the local execution policy."""


@dataclass(frozen=True, slots=True)
class ExecutionPolicy:
    """Explicit capabilities granted to a local executor.

    Read-only probes are allowed by default. Every side effect with externally
    visible consequences requires an explicit policy capability. AWS and
    business mutations additionally require ``ExecutionContext.apply``.
    """

    allow_model_calls: bool = False
    allow_aws_mutations: bool = False
    allow_business_side_effects: bool = False
    require_mutation_idempotency_key: bool = True
    allowed_commands: frozenset[str] = frozenset()
    max_subprocess_seconds: int = 300

    def __post_init__(self) -> None:
        if self.max_subprocess_seconds < 1:
            raise ValueError("max_subprocess_seconds must be positive")


@dataclass(frozen=True, slots=True)
class ExecutionAuthorization:
    """Deterministic authorization result for one probe."""

    allowed: bool
    reason: str

    def require(self) -> None:
        """Raise when this authorization does not permit execution."""

        if not self.allowed:
            raise ExecutionDeniedError(self.reason)


class MutationGuard:
    """Authorize probe execution without inspecting application-specific data."""

    def __init__(self, policy: ExecutionPolicy | None = None) -> None:
        self._policy = policy or ExecutionPolicy()

    @property
    def policy(self) -> ExecutionPolicy:
        return self._policy

    def authorize(
        self,
        probe: ProbeDefinition,
        context: ExecutionContext,
    ) -> ExecutionAuthorization:
        """Return a stable, fail-closed decision for the declared side effect."""

        side_effect = probe.side_effect
        if side_effect in {SideEffectClass.NONE, SideEffectClass.READ_ONLY}:
            return ExecutionAuthorization(True, "local or read-only execution allowed")

        if side_effect is SideEffectClass.MODEL:
            if not self._policy.allow_model_calls:
                return ExecutionAuthorization(False, "model calls are disabled by execution policy")
            return ExecutionAuthorization(True, "model calls explicitly enabled")

        if side_effect in {SideEffectClass.AWS_MUTATION, SideEffectClass.BUSINESS}:
            if not context.apply:
                return ExecutionAuthorization(
                    False,
                    "mutation requires an execution context with apply enabled",
                )
            if self._policy.require_mutation_idempotency_key and probe.idempotency_key_ref is None:
                return ExecutionAuthorization(
                    False,
                    "mutation requires an explicit idempotency key reference",
                )

        if side_effect is SideEffectClass.AWS_MUTATION:
            if not self._policy.allow_aws_mutations:
                return ExecutionAuthorization(False, "AWS mutations are disabled by policy")
            return ExecutionAuthorization(True, "AWS mutations explicitly enabled")

        if side_effect is SideEffectClass.BUSINESS:
            if not self._policy.allow_business_side_effects:
                return ExecutionAuthorization(
                    False,
                    "business side effects are disabled by policy",
                )
            return ExecutionAuthorization(True, "business side effects explicitly enabled")

        return ExecutionAuthorization(False, f"unsupported side effect: {side_effect}")

    def require(self, probe: ProbeDefinition, context: ExecutionContext) -> None:
        """Require authorization for ``probe`` or raise deterministically."""

        self.authorize(probe, context).require()

    def require_command(self, executable: str) -> None:
        """Require an exact executable allow-list match."""

        if not self._policy.allowed_commands:
            raise ExecutionDeniedError("subprocess execution is disabled by policy")
        if executable not in self._policy.allowed_commands:
            raise ExecutionDeniedError(f"command is not allowed by policy: {executable}")
