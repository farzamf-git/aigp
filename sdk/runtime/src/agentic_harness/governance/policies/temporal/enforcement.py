"""Host-side enforcement for stateful temporal policies."""

from __future__ import annotations

from collections.abc import Callable, Iterable
from datetime import datetime
from enum import StrEnum

from pydantic import Field

from agentic_harness.governance.policies.evidence import PolicyEvidence
from agentic_harness.governance.policies.temporal.policy import (
    InvocationEvent,
    TemporalDecision,
    TemporalPolicy,
)
from agentic_harness.shared.contracts import ImmutableSchema, SafeReference


class TemporalEnforcementMode(StrEnum):
    """Stateful host-policy rollout mode."""

    LOG_ONLY = "log_only"
    ENFORCE = "enforce"


class TemporalEnforcementResult(ImmutableSchema):
    """Final stateful policy result and Cedar freshness context."""

    policy_ref: str = Field(min_length=1)
    action: str = Field(min_length=1)
    decision: TemporalDecision
    enforced: bool
    prerequisite_age_seconds: int | None = Field(default=None, ge=0)


class TemporalPolicyDenied(PermissionError):
    """A stateful temporal policy denied the requested action."""

    def __init__(self, result: TemporalEnforcementResult) -> None:
        self.result = result
        super().__init__(f"{result.policy_ref}:{result.decision.reason}")


DecisionObserver = Callable[[TemporalEnforcementResult], None]


class TemporalPolicyEnforcer:
    """Evaluate stateful policy once, emit evidence, and apply rollout mode."""

    def __init__(
        self,
        *,
        mode: TemporalEnforcementMode = TemporalEnforcementMode.LOG_ONLY,
        evidence: PolicyEvidence | None = None,
        observer: DecisionObserver | None = None,
    ) -> None:
        self._mode = mode
        self._evidence = evidence
        self._observer = observer

    @property
    def mode(self) -> TemporalEnforcementMode:
        return self._mode

    def evaluate(
        self,
        *,
        policy: TemporalPolicy,
        action: str,
        history: Iterable[InvocationEvent],
        now: datetime,
        evidence_references: tuple[SafeReference, ...] = (),
    ) -> TemporalEnforcementResult:
        """Evaluate and raise only when an enforced policy denies."""

        events = tuple(history)
        decision = policy.evaluate(
            action,
            events,
            now=now,
            evidence=self._evidence,
            evidence_references=evidence_references,
        )
        result = TemporalEnforcementResult(
            policy_ref=f"temporal-policy:{policy.name}",
            action=action,
            decision=decision,
            enforced=self._mode is TemporalEnforcementMode.ENFORCE,
            prerequisite_age_seconds=policy.prerequisite_age_seconds(
                action,
                events,
                now=now,
            ),
        )
        if self._observer is not None:
            try:
                self._observer(result)
            except Exception:  # noqa: BLE001 - telemetry cannot alter authorization.
                pass
        if result.decision.denied and result.enforced:
            raise TemporalPolicyDenied(result)
        return result
