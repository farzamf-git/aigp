"""Policies SDK public API: Cedar rendering, Gateway rate limits and temporal policy.

Ported from the deleted demo gallery scenarios (owner decision v31) so the
policies capability keeps a direct test of its real public API.
"""

from __future__ import annotations

from datetime import UTC, datetime, timedelta

import pytest

from agentic_harness.governance.policies import (
    CedarPrincipalType,
    FreshnessConstraint,
    InvocationEvent,
    OneTimeConstraint,
    SequenceConstraint,
    SessionLimitConstraint,
    TemporalPolicy,
    gateway_action_group_cedar_policy,
    gateway_decision_test,
    gateway_rate_limit_suite,
    gateway_tool_cedar_policy,
)

GATEWAY_ARN = "arn:aws:bedrock-agentcore:us-east-1:111122223333:gateway/test-gateway-0123456789"
PRINCIPAL = "arn:aws:iam::111122223333:role/agent-test"
PATTERNS = (PRINCIPAL,)
NOW = datetime(2026, 1, 1, 12, tzinfo=UTC)


@pytest.mark.parametrize("action", ["documents___read", "payments___POST:/release"])
def test_tool_cedar_policy_renders_the_exact_reviewed_action(action: str) -> None:
    policy = gateway_tool_cedar_policy(
        name="ExactAction",
        gateway_arn=GATEWAY_ARN,
        tool_actions=(action,),
        principal_type=CedarPrincipalType.IAM,
        principal_id_patterns=PATTERNS,
    )

    assert action in policy.statement
    assert GATEWAY_ARN in policy.statement
    assert f'principal.id == "{PRINCIPAL}"' in policy.statement and " like " not in policy.statement
    assert policy.enforcement_mode.value == "LOG_ONLY"


@pytest.mark.parametrize("principal", ["*", "agent-*", "arn:aws:iam::*:role/agent"])
def test_a_wildcard_principal_is_refused_not_rendered(principal: str) -> None:
    with pytest.raises(ValueError, match="principal_id"):
        gateway_tool_cedar_policy(
            name="Wildcard",
            gateway_arn=GATEWAY_ARN,
            tool_actions=("documents___read",),
            principal_type=CedarPrincipalType.OAUTH,
            principal_id_patterns=(principal,),
        )


def test_action_group_cedar_policy_scopes_to_the_group() -> None:
    policy = gateway_action_group_cedar_policy(
        name="UnderwritingGroup",
        gateway_arn=GATEWAY_ARN,
        action_group="underwriting",
        principal_type=CedarPrincipalType.IAM,
        principal_id_patterns=PATTERNS,
    )

    assert 'AgentCore::Action::"underwriting"' in policy.statement


def test_decision_test_is_rendered_for_a_reviewed_allow() -> None:
    test = gateway_decision_test(
        name="allow",
        principal_type=CedarPrincipalType.IAM,
        principal_id=PRINCIPAL,
        action="underwriting___POST:/invocations",
        gateway_arn=GATEWAY_ARN,
        decision="allow",
        reason=("exact reviewed action",),
        action_groups=("underwriting",),
    )

    assert test["decision"] == "allow"
    assert test["num_errors"] == 0
    assert test["request"]["action"] == 'AgentCore::Action::"underwriting___POST:/invocations"'
    action_entity = next(e for e in test["entities"] if e["uid"]["id"].endswith("/invocations"))
    assert action_entity["parents"] == [{"type": "AgentCore::Action", "id": "underwriting"}]


def test_rate_limit_suite_keeps_dimensions_independent_and_tokens_on_model_only() -> None:
    targets = ("search", "model", "payments")
    policies = gateway_rate_limit_suite(
        target_names=targets,
        token_target_names=("model",),
        target_rpm=600,
        target_tpm=500_000,
        agent_rpm=180,
        agent_tpm=200_000,
        user_rpm=120,
        user_tpm=100_000,
        agent_dimension="$.context.jwt.client_id",
        user_dimension="$.context.jwt.sub",
        user_dimension_is_trusted=True,
    )

    ids = [policy.rate_limit_id for policy in policies]
    assert ids and len(set(ids)) == len(ids)
    assert len({tuple(policy.dimension_keys) for policy in policies}) == len(policies)
    for policy in policies:
        for entry in policy.entries:
            if entry.dimensions.get("targetName") in {"search", "payments"}:
                assert entry.tokens is None


def test_sequence_constraint_allows_after_prerequisite_and_denies_without_it() -> None:
    policy = TemporalPolicy(
        name="sequence", sequence=(SequenceConstraint(action="assess", requires=("verify",)),)
    )
    verified = (InvocationEvent(action="verify", at=NOW - timedelta(minutes=1)),)

    assert policy.evaluate("assess", verified, now=NOW).allowed
    assert policy.evaluate("assess", (), now=NOW).denied


def test_freshness_and_one_time_constraints() -> None:
    policy = TemporalPolicy(
        name="fresh-one-time",
        freshness=(
            FreshnessConstraint(action="release", prerequisite="approve", max_age_seconds=600),
        ),
        one_time=(OneTimeConstraint(action="release"),),
    )
    fresh = (InvocationEvent(action="approve", at=NOW - timedelta(minutes=2)),)
    stale = (InvocationEvent(action="approve", at=NOW - timedelta(minutes=20)),)
    repeated = (*fresh, InvocationEvent(action="release", at=NOW - timedelta(minutes=1)))

    assert policy.evaluate("release", fresh, now=NOW).allowed
    assert policy.evaluate("release", stale, now=NOW).denied
    assert policy.evaluate("release", repeated, now=NOW).denied


def test_session_limit_fails_closed_at_the_budget() -> None:
    policy = TemporalPolicy(
        name="loop-budget",
        session_limit=(SessionLimitConstraint(actions=("tool:a", "tool:b"), max_total=3),),
    )
    history = tuple(
        InvocationEvent(action=name, at=NOW - timedelta(seconds=index + 1))
        for index, name in enumerate(("tool:a", "tool:b", "tool:a"))
    )

    decision = policy.evaluate("tool:b", history, now=NOW)
    assert decision.denied
    assert decision.reason
    assert policy.evaluate("tool:b", history[:2], now=NOW).allowed
