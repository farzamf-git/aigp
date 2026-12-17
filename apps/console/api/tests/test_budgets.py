"""CTL-7 five budget levels: Control rules to one SDK policy, hermetic (no AWS)."""

from decimal import Decimal
from types import SimpleNamespace

import pytest
from pydantic import ValidationError

from agentic_harness.core.control_bundle import BreachAction, BudgetLevel, BudgetRule
from agentic_harness.governance.finops import (
    AllocationContext,
    BudgetAction,
    BudgetContention,
    BudgetGuard,
    BudgetPolicy,
    CostEstimate,
    DynamoDBBudgetLedger,
    InMemoryBudgetLedger,
)
from aigp_console_api.budgets import (
    BREACH_DECISIONS,
    LEVEL_SCOPES,
    NATIVE_ACTIONS,
    budget_view,
    five_level_policy,
    session_policy,
)

SUBJECTS = {BudgetLevel.ACCOUNT: "123456789012", BudgetLevel.LOB: "spoke:a",
            BudgetLevel.USE_CASE: "use-case:a", BudgetLevel.AGENT: "agent:a"}
POLICY = BudgetPolicy(ref="policy:a", mode="enforce", single_request_limit=Decimal("1"),
                      required_scopes=("application", "agent"),
                      limits=({"scope": "application", "window": "day", "amount": "10"},
                              {"scope": "agent", "window": "month", "amount": "5"}))
GATEWAY = "arn:aws:bedrock-agentcore:us-west-2:123456789012:gateway/gw"


def rules(action=BreachAction.REFUSE, **limits):
    return tuple(BudgetRule(level=level, scope_ref=SUBJECTS[BudgetLevel.AGENT if level is BudgetLevel.SESSION
                                                            else level],
                            limit_usd=Decimal(limits.get(level.value, "100")), breach_action=action)
                 for level in BudgetLevel)


def allocation(**update):
    values = dict(application="app:a", environment="env:prod", use_case="use-case:a", agent_ref="agent:a",
                  account_ref="123456789012", lob_ref="spoke:a", session_ref="runtime-session:" + "s" * 40)
    return AllocationContext(**{**values, **update})


def test_every_breach_action_maps_to_exactly_one_native_or_ledger_action():
    assert set(BREACH_DECISIONS) == set(NATIVE_ACTIONS) == set(BreachAction)
    assert len(set(BREACH_DECISIONS.values())) == len(BreachAction)
    for action in BreachAction:
        policy = five_level_policy(POLICY, rules(action), SUBJECTS)
        by_scope = {limit.scope: limit for limit in policy.limits}
        for level, scope in LEVEL_SCOPES.items():
            # The approved binding's agent limit keeps refusing; Control only adds its own levels.
            expected = BudgetAction.DENY if level is BudgetLevel.AGENT else BREACH_DECISIONS[action]
            assert by_scope[scope].on_breach is expected
    assert [row["level"] for row in budget_view(rules())] == [level.value for level in BudgetLevel]


def test_a_control_limit_never_raises_the_approved_binding_limit():
    policy = five_level_policy(POLICY, rules(agent="50"), SUBJECTS)
    assert {limit.scope.value: limit.amount for limit in policy.limits}["agent"] == Decimal("5")
    assert set(map(str, policy.required_scopes)) >= {"account", "lob", "use_case", "agent", "session"}


@pytest.mark.parametrize("source", ["observations", "budgets", "cost-explorer"])
def test_a_breach_rule_that_reads_observations_or_budgets_data_is_refused(source):
    # G-10: a rule has no data source field (frozen v1 schema, extra="forbid"); the ledger decides.
    with pytest.raises(ValidationError):
        BudgetRule(level="lob", scope_ref="spoke:a", limit_usd="1", decision_source=source)


def test_a_request_with_no_workload_identity_is_refused_before_any_hold():
    ledger = InMemoryBudgetLedger()
    policy = five_level_policy(POLICY, rules(), SUBJECTS)
    with pytest.raises(ValueError, match="agent"):
        BudgetGuard(ledger).reserve(estimate=CostEstimate(amount=Decimal("0.1"), rate_card_version="v1"),
                                    allocation=allocation(agent_ref=None), policy=policy)
    assert ledger._reservations == {} and ledger._counters == {}


def test_a_session_over_its_limit_is_refused_with_no_partial_hold_at_any_level():
    ledger = InMemoryBudgetLedger()
    guard = BudgetGuard(ledger)
    policy = five_level_policy(POLICY, rules(session="0.5"), SUBJECTS)
    estimate = CostEstimate(amount=Decimal("0.3"), rate_card_version="v1")
    assert guard.reserve(estimate=estimate, allocation=allocation(), policy=policy).allowed
    before = {key: (c.reserved, c.spent) for key, c in ledger._counters.items()}
    decision = guard.reserve(estimate=estimate, allocation=allocation(), policy=policy)
    assert not decision.allowed and decision.action is BudgetAction.DENY
    assert {key: (c.reserved, c.spent) for key, c in ledger._counters.items()} == before
    # Another session of the same agent still has room; the account and LoB counters are shared.
    other = allocation(session_ref="runtime-session:" + "t" * 40)
    assert guard.reserve(estimate=estimate, allocation=other, policy=policy).allowed


def test_warn_and_throttle_levels_hold_past_their_limit_and_signal():
    for action, expected in ((BreachAction.WARN, BudgetAction.NOTIFY),
                             (BreachAction.THROTTLE, BudgetAction.DEGRADE)):
        guard = BudgetGuard(InMemoryBudgetLedger())
        policy = five_level_policy(POLICY, rules(action, lob="0.2"), SUBJECTS)
        decision = guard.reserve(estimate=CostEstimate(amount=Decimal("0.3"), rate_card_version="v1"),
                                 allocation=allocation(), policy=policy)
        assert decision.allowed and decision.action is expected and decision.reservation is not None


def test_account_and_lob_counters_are_shared_across_applications():
    ledger = InMemoryBudgetLedger()
    guard = BudgetGuard(ledger)
    policy = five_level_policy(POLICY, rules(lob="0.5"), SUBJECTS)
    estimate = CostEstimate(amount=Decimal("0.3"), rate_card_version="v1")
    assert guard.reserve(estimate=estimate, allocation=allocation(), policy=policy).allowed
    assert not guard.reserve(estimate=estimate, allocation=allocation(application="app:b"), policy=policy).allowed


class _Conflict(Exception):
    response = {"CancellationReasons": [{"Code": "TransactionConflict"}], "Error": {"Message": ""}}


def test_transaction_conflict_is_a_bounded_retry_then_contention_never_a_denial():
    attempts = []
    client = SimpleNamespace(exceptions=SimpleNamespace(TransactionCanceledException=_Conflict),
                             transact_write_items=lambda **_k: attempts.append(1) or (_ for _ in ()).throw(_Conflict()))
    table = SimpleNamespace(get_item=lambda **_k: {})
    resource = SimpleNamespace(Table=lambda _name: table, meta=SimpleNamespace(client=client))
    ledger = DynamoDBBudgetLedger("ledger", resource=resource, max_attempts=3)
    policy = five_level_policy(POLICY, rules(), SUBJECTS)
    with pytest.raises(BudgetContention):
        BudgetGuard(ledger).reserve(estimate=CostEstimate(amount=Decimal("0.1"), rate_card_version="v1"),
                                    allocation=allocation(), policy=policy)
    assert len(attempts) == 3


def test_one_transaction_carries_every_level_and_the_hold_row():
    seen = []
    client = SimpleNamespace(exceptions=SimpleNamespace(TransactionCanceledException=_Conflict),
                             transact_write_items=lambda **kwargs: seen.append(kwargs["TransactItems"]))
    table = SimpleNamespace(get_item=lambda **_k: {})
    resource = SimpleNamespace(Table=lambda _name: table, meta=SimpleNamespace(client=client))
    policy = five_level_policy(POLICY, rules(), SUBJECTS)
    BudgetGuard(DynamoDBBudgetLedger("ledger", resource=resource)).reserve(
        estimate=CostEstimate(amount=Decimal("0.1"), rate_card_version="v1"), allocation=allocation(), policy=policy)
    (items,) = seen
    counters = [item["Update"]["Key"]["pk"] for item in items if "Update" in item]
    assert len(counters) == len(policy.limits) and sum("Put" in item for item in items) == 1
    shared = [pk for pk in counters if "#account#" in pk or "#lob#" in pk]
    assert len(shared) == 2 and all(pk.startswith("budget#v2#_#") for pk in shared)


def test_session_policy_is_a_log_only_dogwood_count_until_the_sum_probe():
    rule = rules(session="1")[-1]
    (policy,) = session_policy(rule, gateway_arn=GATEWAY, action="alpha___query", request_ceiling=Decimal("0.25"))
    assert policy.language == "dogwood" and policy.enforcement_mode == "LOG_ONLY"
    assert ">= 4" in policy.statement and "sessionId" in policy.statement
    with pytest.raises(ValueError):
        session_policy(rules()[0], gateway_arn=GATEWAY, action="a", request_ceiling=Decimal("1"))


def test_account_and_lob_counters_live_on_one_shared_table_across_clients():
    seen, tables = [], {}

    class Table:
        def __init__(self, name):
            self.name, self.rows = name, {}

        def get_item(self, Key, **_k):
            row = self.rows.get((Key["pk"], Key["sk"]))
            return {"Item": row} if row else {}

    def table(name):
        return tables.setdefault(name, Table(name))

    def write(TransactItems):
        seen.append(TransactItems)
        for item in TransactItems:
            if "Update" in item:
                update = item["Update"]
                key = update["Key"]
                values = update["ExpressionAttributeValues"]
                table(update["TableName"]).rows[(key["pk"], key["sk"])] = {
                    **key, "reserved": values[":reserved"], "spent": values[":spent"], "version": values[":next"]}

    client = SimpleNamespace(exceptions=SimpleNamespace(TransactionCanceledException=_Conflict),
                             transact_write_items=write)
    resource = SimpleNamespace(Table=table, meta=SimpleNamespace(client=client))
    with pytest.raises(ValueError, match="distinct"):
        DynamoDBBudgetLedger("shared", resource=resource, shared_table_name="shared")
    policy = five_level_policy(POLICY, rules(account="0.5"), SUBJECTS)
    estimate = CostEstimate(amount=Decimal("0.3"), rate_card_version="v1")
    alpha = BudgetGuard(DynamoDBBudgetLedger("ledger-a", resource=resource, shared_table_name="shared"))
    beta = BudgetGuard(DynamoDBBudgetLedger("ledger-b", resource=resource, shared_table_name="shared"))
    assert alpha.reserve(estimate=estimate, allocation=allocation(), policy=policy).allowed
    # Another client on its own ledger table still meets the account total from the first.
    assert not beta.reserve(estimate=estimate, allocation=allocation(application="app:b"), policy=policy).allowed
    (items,) = seen
    for item in items:
        operation = item.get("Update") or item["Put"]
        shared = "#account#" in operation.get("Key", {}).get("pk", "") or "#lob#" in operation.get("Key", {}).get("pk", "")
        assert operation["TableName"] == ("shared" if shared else "ledger-a")
    assert set(tables) == {"shared", "ledger-a", "ledger-b"} and not tables["ledger-b"].rows


def test_rate_limits_file_comes_only_from_configured_throttle_counts():
    from pydantic import TypeAdapter

    from agentic_harness.governance.policies.contracts.traffic import GatewayRateLimitPolicy
    from aigp_console_api.budgets import rate_limits_file

    rules = (
        BudgetRule(level="lob", scope_ref="spoke:a", limit_usd="5", breach_action="throttle",
                   requests_per_minute=120),
        BudgetRule(level="agent", scope_ref="agent:a", limit_usd="5", breach_action="throttle",
                   tokens_per_minute=50000),
        BudgetRule(level="use_case", scope_ref="use-case:a", limit_usd="5", breach_action="throttle"),  # no count
        BudgetRule(level="account", scope_ref="123456789012", limit_usd="9"),  # refuse: never a rate limit
    )
    limits = TypeAdapter(tuple[GatewayRateLimitPolicy, ...]).validate_json(
        rate_limits_file(rules, client_id="client-a", owner_prefix="use-case-a."))
    assert [(item.rate_limit_id, item.entries[0].as_sdk()) for item in limits] == [
        ("use-case-a.lob", {"dimensions": {"$.context.jwt.client_id": "client-a"},
                            "requests": [{"rate": 120.0, "period": "minute"}]}),
        ("use-case-a.agent", {"dimensions": {"$.context.jwt.client_id": "client-a"},
                              "tokens": [{"rate": 50000.0, "period": "minute"}]}),
    ]
    assert rate_limits_file(rules[2:], client_id="client-a", owner_prefix="use-case-a.") == b"[]"
    with pytest.raises(ValueError):
        rate_limits_file(rules[:1] * 2, client_id="client-a", owner_prefix="use-case-a.")
    for bad in ({"breach_action": "refuse", "requests_per_minute": 1},  # counts belong to throttle rules
                {"breach_action": "throttle", "level": "session", "scope_ref": "agent:a", "tokens_per_minute": 1},
                {"breach_action": "throttle", "requests_per_minute": 0}):
        with pytest.raises(ValidationError):
            BudgetRule.model_validate({"level": "lob", "scope_ref": "spoke:a", "limit_usd": "1", **bad})
