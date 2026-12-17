"""Portable governance contracts for loops, graphs, joins, and verification."""

from __future__ import annotations

from dataclasses import dataclass
from decimal import Decimal
from enum import StrEnum


class TerminalReason(StrEnum):
    """Stable, provider-neutral reasons an orchestration may terminate."""

    COMPLETED = "completed"
    VERIFIED = "verified"
    ABSTAINED = "abstained"
    LIMIT_EXHAUSTED = "limit_exhausted"
    NO_PROGRESS = "no_progress"
    POLICY_DENIED = "policy_denied"
    CANCELLED = "cancelled"
    COMPENSATED = "compensated"
    HUMAN_REVIEW = "human_review"
    DEAD_LETTERED = "dead_lettered"
    FAILED = "failed"


class JoinMode(StrEnum):
    """How dependency results make a graph node eligible."""

    ALL = "all"
    ANY = "any"
    QUORUM = "quorum"


@dataclass(frozen=True, slots=True)
class JoinPolicy:
    """Deterministic fan-in contract for one graph node."""

    mode: JoinMode = JoinMode.ALL
    quorum: int | None = None

    def __post_init__(self) -> None:
        if self.mode is JoinMode.QUORUM:
            if self.quorum is None or self.quorum < 1:
                raise ValueError("quorum joins require quorum >= 1")
        elif self.quorum is not None:
            raise ValueError("quorum is only valid for JoinMode.QUORUM")

    def satisfied(self, dependencies: tuple[str, ...], completed: set[str]) -> bool:
        """Return whether a dependency set satisfies this join."""

        if not dependencies:
            return True
        matched = len(set(dependencies) & completed)
        if self.mode is JoinMode.ALL:
            return matched == len(dependencies)
        if self.mode is JoinMode.ANY:
            return matched >= 1
        return matched >= (self.quorum or 1)


class VerificationIndependence(StrEnum):
    """Dimensions that may separate maker and checker execution."""

    IDENTITY = "identity"
    AUTHORITY = "authority"
    PROMPT = "prompt"
    MODEL = "model"
    TOOLS = "tools"
    EVIDENCE_SOURCE = "evidence_source"


@dataclass(frozen=True, slots=True)
class AcceptanceCriteria:
    """Machine-readable reference to the result acceptance contract."""

    contract_ref: str
    required_evidence_refs: tuple[str, ...] = ()
    minimum_confidence: float | None = None

    def __post_init__(self) -> None:
        if not self.contract_ref.strip():
            raise ValueError("AcceptanceCriteria.contract_ref must be non-empty")
        if len(self.required_evidence_refs) != len(set(self.required_evidence_refs)):
            raise ValueError("required_evidence_refs must be unique")
        if self.minimum_confidence is not None and not 0 <= self.minimum_confidence <= 1:
            raise ValueError("minimum_confidence must be between 0 and 1")


@dataclass(frozen=True, slots=True)
class VerificationPolicy:
    """Independent checker requirements and bounded rejection behavior."""

    checker_role_ref: str
    maker_role_refs: tuple[str, ...]
    independence: tuple[VerificationIndependence, ...] = (
        VerificationIndependence.IDENTITY,
        VerificationIndependence.AUTHORITY,
    )
    rejection_reason: TerminalReason = TerminalReason.HUMAN_REVIEW
    max_rechecks: int = 0

    def __post_init__(self) -> None:
        if not self.checker_role_ref.strip():
            raise ValueError("VerificationPolicy.checker_role_ref must be non-empty")
        if not self.maker_role_refs:
            raise ValueError("VerificationPolicy.maker_role_refs must be non-empty")
        if len(self.maker_role_refs) != len(set(self.maker_role_refs)):
            raise ValueError("VerificationPolicy.maker_role_refs must be unique")
        if self.checker_role_ref in self.maker_role_refs:
            raise ValueError("checker_role_ref must be independent from maker_role_refs")
        if not self.independence:
            raise ValueError("VerificationPolicy requires at least one independence dimension")
        if len(self.independence) != len(set(self.independence)):
            raise ValueError("VerificationPolicy.independence must be unique")
        if not 0 <= self.max_rechecks <= 10:
            raise ValueError("VerificationPolicy.max_rechecks must be between 0 and 10")


@dataclass(frozen=True, slots=True)
class DynamicExpansionPolicy:
    """Signed allowlist for bounded runtime graph expansion."""

    manifest_ref: str
    max_nodes: int
    allowed_target_refs: frozenset[str] = frozenset()

    def __post_init__(self) -> None:
        if not self.manifest_ref.strip():
            raise ValueError("DynamicExpansionPolicy.manifest_ref must be non-empty")
        if not 1 <= self.max_nodes <= 100:
            raise ValueError("DynamicExpansionPolicy.max_nodes must be between 1 and 100")


@dataclass(frozen=True, slots=True)
class ExecutionLimits:
    """Execution envelope consumed by orchestration and enforced by owning controls.

    Orchestration directly enforces structural counters and elapsed time. Token,
    tool, retry, and cost totals are supplied by injected usage providers such as
    FinOps, Gateway, inference, or Durable Execution.
    """

    max_iterations: int = 100
    max_node_invocations: int = 1_000
    max_handoffs: int = 1_000
    max_elapsed_seconds: float = 172_800
    max_retries: int | None = None
    max_tool_calls: int | None = None
    max_input_tokens: int | None = None
    max_output_tokens: int | None = None
    max_cost_usd: Decimal | None = None
    max_no_progress_iterations: int = 3
    convergence_threshold: float | None = None

    def __post_init__(self) -> None:
        positive = {
            "max_iterations": self.max_iterations,
            "max_node_invocations": self.max_node_invocations,
            "max_handoffs": self.max_handoffs,
            "max_elapsed_seconds": self.max_elapsed_seconds,
            "max_no_progress_iterations": self.max_no_progress_iterations,
        }
        for name, value in positive.items():
            if value <= 0:
                raise ValueError(f"{name} must be > 0")
        optional_non_negative = {
            "max_retries": self.max_retries,
            "max_tool_calls": self.max_tool_calls,
            "max_input_tokens": self.max_input_tokens,
            "max_output_tokens": self.max_output_tokens,
            "max_cost_usd": self.max_cost_usd,
        }
        for name, value in optional_non_negative.items():
            if value is not None and value < 0:
                raise ValueError(f"{name} must be >= 0")
        if self.convergence_threshold is not None and not 0 <= self.convergence_threshold <= 1:
            raise ValueError("convergence_threshold must be between 0 and 1")


@dataclass(frozen=True, slots=True)
class CoordinationPolicy:
    """Requirements for typed agent-to-agent delivery."""

    require_acknowledgement: bool = True
    require_idempotency_key: bool = True
    acknowledgement_timeout_seconds: int = 30
    max_delivery_attempts: int = 3

    def __post_init__(self) -> None:
        if self.acknowledgement_timeout_seconds < 1:
            raise ValueError("acknowledgement_timeout_seconds must be >= 1")
        if not 1 <= self.max_delivery_attempts <= 20:
            raise ValueError("max_delivery_attempts must be between 1 and 20")


class PolicySessionScope(StrEnum):
    """Logical scope used for AgentCore session-history policy."""

    TASK = "task"
    CONVERSATION = "conversation"


@dataclass(frozen=True, slots=True)
class DurableCompatibilityPolicy:
    """Version references bound to workflow history and replay evidence."""

    contract_bundle_ref: str
    adapter_version: str
    worker_build_id: str
    policy_session_scope: PolicySessionScope = PolicySessionScope.TASK

    def __post_init__(self) -> None:
        for name, value in (
            ("contract_bundle_ref", self.contract_bundle_ref),
            ("adapter_version", self.adapter_version),
            ("worker_build_id", self.worker_build_id),
        ):
            if not value.strip():
                raise ValueError(f"DurableCompatibilityPolicy.{name} must be non-empty")


__all__ = [
    "AcceptanceCriteria",
    "CoordinationPolicy",
    "DurableCompatibilityPolicy",
    "DynamicExpansionPolicy",
    "ExecutionLimits",
    "JoinMode",
    "JoinPolicy",
    "PolicySessionScope",
    "TerminalReason",
    "VerificationIndependence",
    "VerificationPolicy",
]
