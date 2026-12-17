"""Host temporal constraints for internal, local, and non-Gateway actions.

AgentCore Dogwood temporal policies are the primary stateful authorization
mechanism for Gateway-mediated MCP tool calls. Four useful guardrails still
need a host evaluator when an action never crosses that Gateway boundary or
when the deployed provider schema explicitly cannot materialize the equivalent
native aggregate:

* **sequence** — action B may run only after action A has already succeeded
  (e.g. ``eligibility:assess`` only after ``data:enrich``).
* **one-time** — an action may run at most N times within a session (e.g. a
  disbursement is a one-shot).
* **freshness** — an action requires a prerequisite that completed within a
  bounded age (e.g. a credit pull no older than 10 minutes).
* **cooperative session limit** — a set of cooperating actions shares a single
  budget of invocations within a session (defence against runaway agent loops).

This module evaluates those constraints offline against supplied authoritative
history. It must not be used as a second authorization interceptor around a
Gateway-mediated tool: one configured owner must enforce each constraint.
:meth:`FreshnessConstraint.as_cedar_condition` remains a compatibility helper
for consumers that project trusted context into a stateless Cedar decision.

The module stays free of any AWS SDK import so it remains safe to import on the
request path and in the policy authoring/deploy tooling alike.
"""

from __future__ import annotations

from collections.abc import Iterable, Sequence
from datetime import datetime, timedelta
from enum import StrEnum

from pydantic import Field, model_validator

from agentic_harness.governance.policies.evidence import PolicyEvidence
from agentic_harness.shared.contracts import ImmutableSchema, SafeReference


class TemporalConstraintKind(StrEnum):
    """The stateful guardrail a constraint expresses."""

    SEQUENCE = "sequence"
    ONE_TIME = "one_time"
    FRESHNESS = "freshness"
    SESSION_LIMIT = "session_limit"


class InvocationEvent(ImmutableSchema):
    """One completed action within a cooperative session.

    ``action`` is the logical action name (e.g. ``data:enrich``). ``at`` is the
    completion time (timezone-aware). ``succeeded`` distinguishes a completed
    prerequisite from a failed attempt — sequence/freshness only count successes.
    """

    action: str = Field(min_length=1, max_length=128)
    at: datetime
    succeeded: bool = True

    @model_validator(mode="after")
    def _require_tzaware(self) -> InvocationEvent:
        if self.at.tzinfo is None:
            raise ValueError("InvocationEvent.at must be timezone-aware")
        return self


class TemporalDecision(ImmutableSchema):
    """Outcome of evaluating a temporal constraint set."""

    allowed: bool
    reason: str

    @property
    def denied(self) -> bool:
        return not self.allowed


class SequenceConstraint(ImmutableSchema):
    """``action`` may run only after every prerequisite has succeeded."""

    kind: TemporalConstraintKind = TemporalConstraintKind.SEQUENCE
    action: str = Field(min_length=1, max_length=128)
    requires: tuple[str, ...] = Field(min_length=1)

    def check(self, action: str, history: Sequence[InvocationEvent], now: datetime) -> str | None:
        del now
        if action != self.action:
            return None
        satisfied = {event.action for event in history if event.succeeded}
        missing = [prereq for prereq in self.requires if prereq not in satisfied]
        if missing:
            return f"sequence_prerequisite_missing:{','.join(sorted(missing))}"
        return None


class OneTimeConstraint(ImmutableSchema):
    """``action`` may run at most ``max_uses`` times in a session/window."""

    kind: TemporalConstraintKind = TemporalConstraintKind.ONE_TIME
    action: str = Field(min_length=1, max_length=128)
    max_uses: int = Field(default=1, ge=1)
    window_seconds: int | None = Field(default=None, ge=1, le=86_400)

    def check(self, action: str, history: Sequence[InvocationEvent], now: datetime) -> str | None:
        if action != self.action:
            return None
        cutoff = now - timedelta(seconds=self.window_seconds) if self.window_seconds else None
        uses = sum(
            1
            for event in history
            if event.action == self.action and (cutoff is None or event.at >= cutoff)
        )
        if uses >= self.max_uses:
            return f"one_time_limit_exceeded:{self.action}:{uses}/{self.max_uses}"
        return None


class FreshnessConstraint(ImmutableSchema):
    """``action`` requires ``prerequisite`` to have succeeded within ``max_age``."""

    kind: TemporalConstraintKind = TemporalConstraintKind.FRESHNESS
    action: str = Field(min_length=1, max_length=128)
    prerequisite: str = Field(min_length=1, max_length=128)
    max_age_seconds: int = Field(ge=1, le=86_400)

    @property
    def max_age(self) -> timedelta:
        return timedelta(seconds=self.max_age_seconds)

    def check(self, action: str, history: Sequence[InvocationEvent], now: datetime) -> str | None:
        if action != self.action:
            return None
        completions = [
            event.at for event in history if event.action == self.prerequisite and event.succeeded
        ]
        if not completions:
            return f"freshness_prerequisite_missing:{self.prerequisite}"
        newest = max(completions)
        if now - newest > self.max_age:
            return f"freshness_expired:{self.prerequisite}:{int((now - newest).total_seconds())}s"
        return None

    def as_cedar_condition(self, context_age_key: str = "context.prerequisiteAgeSeconds") -> str:
        """Render the advisory Cedar ``when`` clause the engine *can* enforce.

        Freshness is expressible statelessly if the host populates a trusted
        prerequisite age. Native AgentCore Dogwood policy is preferred for
        Gateway-mediated actions; this helper serves non-Gateway integrations.
        """
        return f"when {{ {context_age_key} <= {self.max_age_seconds} }}"


class SessionLimitConstraint(ImmutableSchema):
    """Cooperating ``actions`` share one budget of ``max_total`` invocations."""

    kind: TemporalConstraintKind = TemporalConstraintKind.SESSION_LIMIT
    actions: tuple[str, ...] = Field(min_length=1)
    max_total: int = Field(ge=1)

    def check(self, action: str, history: Sequence[InvocationEvent], now: datetime) -> str | None:
        del now
        if action not in self.actions:
            return None
        members = set(self.actions)
        used = sum(1 for event in history if event.action in members)
        if used >= self.max_total:
            return f"session_limit_exceeded:{used}/{self.max_total}"
        return None


TemporalConstraint = (
    SequenceConstraint | OneTimeConstraint | FreshnessConstraint | SessionLimitConstraint
)


class TemporalPolicy(ImmutableSchema):
    """An ordered set of temporal constraints evaluated as a fail-closed AND.

    :meth:`evaluate` denies on the first violated constraint (fail closed) and
    otherwise allows. History is the set of prior invocation events for the
    current cooperative session; ``now`` defaults to the caller's clock.
    """

    name: str = Field(min_length=1, max_length=64, pattern=r"^[A-Za-z][A-Za-z0-9_-]*$")
    sequence: tuple[SequenceConstraint, ...] = ()
    one_time: tuple[OneTimeConstraint, ...] = ()
    freshness: tuple[FreshnessConstraint, ...] = ()
    session_limit: tuple[SessionLimitConstraint, ...] = ()

    @model_validator(mode="after")
    def _require_at_least_one(self) -> TemporalPolicy:
        if not (self.sequence or self.one_time or self.freshness or self.session_limit):
            raise ValueError("a TemporalPolicy requires at least one constraint")
        return self

    @property
    def constraints(self) -> tuple[TemporalConstraint, ...]:
        return (*self.sequence, *self.one_time, *self.freshness, *self.session_limit)

    def evaluate(
        self,
        action: str,
        history: Iterable[InvocationEvent],
        *,
        now: datetime,
        evidence: PolicyEvidence | None = None,
        evidence_references: tuple[SafeReference, ...] = (),
    ) -> TemporalDecision:
        """Return the first violation as a deny, else allow (fail closed)."""
        if now.tzinfo is None:
            raise ValueError("evaluate(now=...) must be timezone-aware")
        events = tuple(history)
        for constraint in self.constraints:
            reason = constraint.check(action, events, now)
            if reason is not None:
                decision = TemporalDecision(allowed=False, reason=reason)
                if evidence is not None:
                    evidence.authorization_decision(
                        policy=self.name,
                        action=action,
                        allowed=False,
                        reason=reason,
                        references=evidence_references,
                    )
                return decision
        decision = TemporalDecision(allowed=True, reason="temporal_constraints_satisfied")
        if evidence is not None:
            evidence.authorization_decision(
                policy=self.name,
                action=action,
                allowed=True,
                reason=decision.reason,
                references=evidence_references,
            )
        return decision

    def prerequisite_age_seconds(
        self,
        action: str,
        history: Iterable[InvocationEvent],
        *,
        now: datetime,
    ) -> int | None:
        """Age (seconds) of the freshest prerequisite for ``action``'s freshness rule.

        This is the value the freshness advisory Cedar clause
        (:meth:`FreshnessConstraint.as_cedar_condition`, keyed on
        ``context.prerequisiteAgeSeconds``) expects the host to inject into the
        request context. Returns the smallest age across the freshness
        constraints that gate ``action`` (the tightest to satisfy), or ``None``
        when no freshness constraint applies or no successful prerequisite
        exists yet (the offline :meth:`evaluate` already denies the latter).
        """
        if now.tzinfo is None:
            raise ValueError("prerequisite_age_seconds(now=...) must be timezone-aware")
        events = tuple(history)
        ages: list[int] = []
        for constraint in self.freshness:
            if constraint.action != action:
                continue
            completions = [
                event.at
                for event in events
                if event.action == constraint.prerequisite and event.succeeded
            ]
            if completions:
                ages.append(int((now - max(completions)).total_seconds()))
        return min(ages) if ages else None
