"""Five budget levels on the request path (CTL-7, gap 46).

Control's resolved rules (account, LoB, use case, agent, session) become extra
limits of the client's SDK ``BudgetPolicy``. Every level is one counter of the
same SDK reservation, so the ledger takes every level's hold in one
``TransactWriteItems`` or none of them. Money decisions read only that
synchronous ledger (G-10). Each breach action maps to one action:

- refuse: the ledger refuses the hold, 403 ``BUDGET_EXCEEDED`` passes through;
- throttle: the hold is kept and the Gateway ``requests`` rate limit throttles (native);
- warn: the hold is kept and the decision is ``notify`` (a Budgets alert is the native echo).
"""

from __future__ import annotations

from decimal import ROUND_FLOOR, Decimal

from pydantic import TypeAdapter

from agentic_harness.core.control_bundle import BreachAction, BudgetLevel, BudgetRule
from agentic_harness.core.gateway_policies import GatewayPolicy, PolicyLanguage
from agentic_harness.governance.finops import BudgetAction, BudgetPolicy, BudgetScope, BudgetWindow
from agentic_harness.governance.policies.contracts.budgets import DogwoodSessionBudget
from agentic_harness.governance.policies.contracts.traffic import (
    GatewayRateLimitEntry,
    GatewayRateLimitPolicy,
    Rate,
)

LEVELS = tuple(BudgetLevel)
LEVEL_SCOPES = {
    BudgetLevel.ACCOUNT: BudgetScope.ACCOUNT,
    BudgetLevel.LOB: BudgetScope.LOB,
    BudgetLevel.USE_CASE: BudgetScope.USE_CASE,
    BudgetLevel.AGENT: BudgetScope.AGENT,
    BudgetLevel.SESSION: BudgetScope.SESSION,
}
BREACH_DECISIONS = {
    BreachAction.REFUSE: BudgetAction.DENY,
    BreachAction.THROTTLE: BudgetAction.DEGRADE,
    BreachAction.WARN: BudgetAction.NOTIFY,
}
NATIVE_ACTIONS = {
    BreachAction.REFUSE: "ledger:hold-refused",
    BreachAction.THROTTLE: "gateway:rate-limit",
    BreachAction.WARN: "ledger:notify",
}
# shortcut: one calendar-month window per level; a per-level window field comes with EXE-7's slices.
WINDOW = BudgetWindow.MONTH


def rule_subject(rule: BudgetRule, subjects: dict[BudgetLevel, str]) -> str:
    """The identity a rule must name; a session rule caps each session of its agent."""

    return subjects[BudgetLevel.AGENT if rule.level is BudgetLevel.SESSION else rule.level]


def five_level_policy(policy: BudgetPolicy, rules: tuple[BudgetRule, ...],
                      subjects: dict[BudgetLevel, str]) -> BudgetPolicy:
    """Add one limit per Control level to the approved policy; a binding limit is never raised."""

    limits = {(limit.scope, limit.window): limit for limit in policy.limits}
    required = list(policy.required_scopes)
    for rule in rules:
        if rule.scope_ref != rule_subject(rule, subjects):
            raise ValueError(f"The {rule.level} budget names another scope than this client")
        scope = LEVEL_SCOPES[rule.level]
        prior = limits.get((scope, WINDOW))
        limits[(scope, WINDOW)] = {
            "scope": scope, "window": WINDOW,
            "amount": min(rule.limit_usd, prior.amount) if prior else rule.limit_usd,
            # The approved binding's own limit always refuses; Control cannot soften it.
            "on_breach": prior.on_breach if prior else BREACH_DECISIONS[rule.breach_action],
        }
        if scope not in required:
            required.append(scope)
    return BudgetPolicy.model_validate({
        **policy.model_dump(), "required_scopes": required,
        "limits": [limit if isinstance(limit, dict) else limit.model_dump() for limit in limits.values()]})


def session_policy(rule: BudgetRule, *, gateway_arn: str, action: str,
                   request_ceiling: Decimal) -> tuple[GatewayPolicy, ...]:
    """The Dogwood session policy for the CTL-5 policy path; it starts ``LOG_ONLY``.

    shortcut: a per-session ``count`` (limit / request ceiling) until the D1 probe shows Dogwood
    ``sum`` takes cost as an input; the money limit stays in the ledger hold either way.
    """

    if rule.level is not BudgetLevel.SESSION:
        raise ValueError("Only a session budget has a Dogwood session policy")
    count = int((rule.limit_usd / request_ceiling).to_integral_value(rounding=ROUND_FLOOR))
    spec = DogwoodSessionBudget(name="AigpSessionBudget", gateway_arn=gateway_arn, action=action,
                                window="24h", max_requests=max(count, 1))
    return tuple(GatewayPolicy(name=item.name, language=PolicyLanguage.DOGWOOD, statement=item.statement)
                 for item in spec.policies())


def budget_view(rules: tuple[BudgetRule, ...]) -> list[dict]:
    """The five levels in order, each with its limit, breach action and the one action it maps to."""

    by_level = {rule.level: rule for rule in rules}
    return [{"level": level.value,
             "scope_ref": by_level[level].scope_ref if level in by_level else None,
             "limit_usd": str(by_level[level].limit_usd) if level in by_level else None,
             "breach_action": by_level[level].breach_action.value if level in by_level else None,
             "maps_to": NATIVE_ACTIONS[by_level[level].breach_action] if level in by_level else None}
            for level in LEVELS]


# The Gateway JWT dimension for the caller's Cognito client; the Gateway keeps one bucket per value.
CLIENT_DIMENSION = "$.context.jwt.client_id"


def gateway_rate_limits(rules: tuple[BudgetRule, ...], *, client_id: str,
                        owner_prefix: str) -> tuple[GatewayRateLimitPolicy, ...]:
    """The hook-up flow's rate-limits file for one client (CTL-7, read by the EXE-1 ``rate_limits`` step).

    Only throttle rules with configured counts write a Gateway limit; a throttle rule with no count
    writes none (no price-based conversion). The Gateway counts per caller, so an account or LoB
    count limits each client in that scope, not their total.
    """
    limits = []
    for rule in rules:
        if rule.requests_per_minute is None and rule.tokens_per_minute is None:
            continue
        limits.append(GatewayRateLimitPolicy(
            rate_limit_id=f"{owner_prefix}{rule.level.value.replace('_', '-')}",
            description=f"CTL-7 {rule.level.value} throttle for {rule.scope_ref}"[:512],
            dimension_keys=(CLIENT_DIMENSION,),
            entries=(GatewayRateLimitEntry(
                dimensions={CLIENT_DIMENSION: client_id},
                requests=None if rule.requests_per_minute is None else Rate(rate=rule.requests_per_minute),
                tokens=None if rule.tokens_per_minute is None else Rate(rate=rule.tokens_per_minute)),)))
    if len({limit.rate_limit_id for limit in limits}) != len(limits):
        raise ValueError("One throttle count per budget level")
    return tuple(limits)


def rate_limits_file(rules: tuple[BudgetRule, ...], *, client_id: str, owner_prefix: str) -> bytes:
    """Serialize the limits in the shape the hook-up step validates (``tuple[GatewayRateLimitPolicy]``)."""
    return TypeAdapter(tuple[GatewayRateLimitPolicy, ...]).dump_json(
        gateway_rate_limits(rules, client_id=client_id, owner_prefix=owner_prefix))
