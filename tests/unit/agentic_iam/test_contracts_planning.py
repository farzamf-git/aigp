"""Focused tests for IAM contracts, diffing, and least-privilege validation."""

from agentic_harness_delivery.iam import (
    IamChangeKind,
    IamFindingSeverity,
    RoleSnapshot,
    RoleSpec,
    TrustAction,
    TrustCondition,
    TrustPrincipalType,
    inline_policy,
    inline_policy_name,
    plan_role,
    trust_policy,
    validate_role,
)


def _role(*statements: dict) -> RoleSpec:
    return RoleSpec(
        name="example-runtime",
        assumed_by="bedrock-agentcore.amazonaws.com",
        description="Example runtime",
        policy_statements=list(statements),
        tags=(("agentic:owner", "platform"),),
    )


def test_passrole_wildcard_is_error_and_service_constraint_is_required() -> None:
    role = _role(
        {
            "Sid": "UnsafePassRole",
            "Effect": "Allow",
            "Action": ["iam:PassRole"],
            "Resource": "*",
        }
    )

    findings = validate_role(role)

    assert {item.code for item in findings} == {
        "iam.passrole_wildcard",
        "iam.passrole_missing_service",
    }
    assert (
        next(item for item in findings if item.code == "iam.passrole_wildcard").severity
        is IamFindingSeverity.ERROR
    )


def test_scoped_passrole_with_service_condition_has_no_finding() -> None:
    role = _role(
        {
            "Sid": "PassRuntimeRole",
            "Effect": "Allow",
            "Action": ["iam:PassRole"],
            "Resource": "arn:aws:iam::123456789012:role/agentic/runtime",
            "Condition": {
                "StringEquals": {"iam:PassedToService": "bedrock-agentcore.amazonaws.com"}
            },
        }
    )

    assert validate_role(role) == ()


def test_for_all_values_requires_same_key_null_guard() -> None:
    role = _role(
        {
            "Sid": "CreateWithTags",
            "Effect": "Allow",
            "Action": ["iam:TagRole"],
            "Resource": "arn:aws:iam::123456789012:role/agentic/*",
            "Condition": {"ForAllValues:StringEquals": {"aws:TagKeys": ["agentic:owner"]}},
        }
    )

    finding = validate_role(role)[0]

    assert finding.code == "iam.for_all_values_missing_null_guard"
    assert finding.severity is IamFindingSeverity.ERROR


def test_federated_trust_keeps_provider_conditions_without_source_account() -> None:
    document = trust_policy(
        "arn:aws:iam::123456789012:oidc-provider/idp.example.com",
        principal_type=TrustPrincipalType.FEDERATED,
        actions=(TrustAction.ASSUME_ROLE_WITH_WEB_IDENTITY,),
        source_account="123456789012",
        conditions=(
            TrustCondition(
                operator="StringEquals",
                key="idp.example.com:aud",
                values=("agentic-runtime",),
            ),
        ),
    )

    statement = document["Statement"][0]
    assert statement["Principal"] == {
        "Federated": "arn:aws:iam::123456789012:oidc-provider/idp.example.com"
    }
    assert statement["Condition"]["StringEquals"] == {"idp.example.com:aud": "agentic-runtime"}
    assert "aws:SourceAccount" not in statement["Condition"]["StringEquals"]


def test_role_plan_is_no_change_when_observed_state_matches() -> None:
    role = _role(
        {
            "Sid": "Invoke",
            "Effect": "Allow",
            "Action": ["bedrock:InvokeModel"],
            "Resource": "arn:aws:bedrock:*::foundation-model/example",
        }
    )
    observed = RoleSnapshot(
        name=role.name,
        arn="arn:aws:iam::123456789012:role/example-runtime",
        trust_policy=trust_policy(role.assumed_by, source_account="123456789012"),
        inline_policies=((inline_policy_name(role), inline_policy(role)),),
        description=role.description,
        path="/",
        maximum_session_seconds=3600,
        tags=role.tags,
    )

    plan = plan_role(role, observed, source_account="123456789012")

    assert [change.kind for change in plan.changes] == [IamChangeKind.NO_CHANGE]
    assert plan.findings == ()


def test_unowned_observed_tags_do_not_create_drift() -> None:
    role = _role(
        {
            "Sid": "Invoke",
            "Effect": "Allow",
            "Action": ["bedrock:InvokeModel"],
            "Resource": "arn:aws:bedrock:*::foundation-model/example",
        }
    )
    observed = RoleSnapshot(
        name=role.name,
        arn="arn:aws:iam::123456789012:role/example-runtime",
        trust_policy=trust_policy(role.assumed_by, source_account="123456789012"),
        inline_policies=((inline_policy_name(role), inline_policy(role)),),
        description=role.description,
        tags=(*role.tags, ("cloudformation:stack", "external")),
    )

    plan = plan_role(role, observed, source_account="123456789012")

    assert [change.kind for change in plan.changes] == [IamChangeKind.NO_CHANGE]


def test_role_plan_explains_trust_policy_and_policy_drift() -> None:
    role = _role(
        {
            "Sid": "Invoke",
            "Effect": "Allow",
            "Action": ["bedrock:InvokeModel"],
            "Resource": "arn:aws:bedrock:*::foundation-model/example",
        }
    )
    observed = RoleSnapshot(
        name=role.name,
        arn="arn:aws:iam::123456789012:role/example-runtime",
        trust_policy=trust_policy(role.assumed_by),
        inline_policies=(),
        description=role.description,
        tags=role.tags,
    )

    plan = plan_role(role, observed, source_account="123456789012")

    assert {change.kind for change in plan.changes} == {
        IamChangeKind.UPDATE_TRUST,
        IamChangeKind.UPDATE_INLINE_POLICY,
    }
