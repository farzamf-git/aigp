"""Production-hardening tests for immutable IAM ownership and AWS behavior."""

from __future__ import annotations

import json
from hashlib import sha256
from types import SimpleNamespace

import pytest
from botocore.session import Session

from agentic_harness.governance.policies import CedarPrincipalType
from agentic_harness.shared.config.features import BaseGatewayConfig
from agentic_harness_delivery.iam import (
    AssumeRoleSessionRequest,
    AwsIamProvider,
    AwsPolicyType,
    AwsPolicyValidationFinding,
    IamLifecycleService,
    IamOperationStatus,
    IamProfile,
    IamValidationError,
    PolicySimulationDecision,
    PolicySimulationEvidence,
    PolicySimulationRequest,
    RoleSnapshot,
    RoleSpec,
    TrustAction,
    TrustPrincipalType,
    assume_role_request_from_identity,
    plan_role,
    simulation_plan_for_role,
    trust_policy,
)
from agentic_harness_delivery.iam.integrations import IdentitySessionEvidence
from agentic_harness_testing.aws_shapes import shaped


def _statement() -> dict:
    return {
        "Sid": "Read",
        "Effect": "Allow",
        "Action": ["s3:GetObject"],
        "Resource": "arn:aws:s3:::example/*",
    }


def test_role_spec_deep_freezes_policy_and_declares_owned_surfaces() -> None:
    original = _statement()
    role = RoleSpec(
        name="runtime",
        assumed_by="bedrock-agentcore.amazonaws.com",
        description="runtime",
        policy_statements=[original],
        permissions_boundary_arn="arn:aws:iam::123456789012:policy/runtime-boundary",
        owned_permissions_boundary_arns=("arn:aws:iam::123456789012:policy/runtime-boundary",),
        managed_policy_arns=("arn:aws:iam::123456789012:policy/runtime-observed",),
        owned_managed_policy_arns=("arn:aws:iam::123456789012:policy/runtime-observed",),
        owned_inline_policy_prefix="runtime-",
        owned_tag_prefixes=("agentic:",),
    )

    original["Action"].append("s3:DeleteObject")

    assert role.policy_statements[0]["Action"] == ("s3:GetObject",)
    with pytest.raises(TypeError):
        role.policy_statements[0]["Effect"] = "Deny"


def test_role_snapshot_deep_freezes_nested_trust_and_inline_policy_documents() -> None:
    snapshot = RoleSnapshot(
        name="runtime",
        arn="arn:aws:iam::123456789012:role/runtime",
        trust_policy={
            "Version": "2012-10-17",
            "Statement": [{"Condition": {"StringEquals": {"aws:SourceAccount": "123"}}}],
        },
        inline_policies=(
            (
                "runtime-inline",
                {"Version": "2012-10-17", "Statement": [_statement()]},
            ),
        ),
    )

    with pytest.raises(TypeError):
        snapshot.trust_policy["Statement"][0]["Effect"] = "Allow"
    with pytest.raises(TypeError):
        snapshot.inline_policies[0][1]["Statement"][0]["Effect"] = "Deny"


def test_simulation_plan_keeps_condition_context_local_to_each_statement() -> None:
    role = RoleSpec(
        name="runtime",
        assumed_by="bedrock-agentcore.amazonaws.com",
        description="runtime",
        policy_statements=[
            {
                "Sid": "IdentityMetrics",
                "Effect": "Allow",
                "Action": "cloudwatch:PutMetricData",
                "Resource": "*",
                "Condition": {"StringEquals": {"cloudwatch:namespace": "AgenticIdentity"}},
            },
            {
                "Sid": "ApplicationSignalsMetrics",
                "Effect": "Allow",
                "Action": "cloudwatch:PutMetricData",
                "Resource": "*",
                "Condition": {"StringEquals": {"cloudwatch:namespace": "ApplicationSignals"}},
            },
        ],
    )

    plan = simulation_plan_for_role(role)

    assert [request.context_entries for request in plan.requests] == [
        (("cloudwatch:namespace", "string", ("AgenticIdentity",)),),
        (("cloudwatch:namespace", "string", ("ApplicationSignals",)),),
    ]


def test_simulation_plan_preserves_single_value_set_operator_context_type() -> None:
    role = RoleSpec(
        name="evaluation-lifecycle-operator",
        assumed_by="arn:aws:iam::123456789012:root",
        description="attributed role bridge",
        policy_statements=[
            {
                "Sid": "AssumeAttributedOwner",
                "Effect": "Allow",
                "Action": [
                    "sts:AssumeRole",
                    "sts:SetSourceIdentity",
                    "sts:TagSession",
                ],
                "Resource": (
                    "arn:aws:iam::123456789012:role/"
                    "example-agent-evaluation-EvaluationRunnerRole-*"
                ),
                "Condition": {
                    "StringLike": {
                        "sts:SourceIdentity": "consumer-evaluation-*",
                    },
                    "StringEquals": {
                        "aws:RequestTag/workload": "example-agent",
                    },
                    "ForAllValues:StringEquals": {
                        "aws:TagKeys": ["workload"],
                    },
                },
            },
        ],
    )

    plan = simulation_plan_for_role(role)

    assert plan.requests[0].context_entries == (
        ("aws:RequestTag/workload", "string", ("example-agent",)),
        ("aws:TagKeys", "stringList", ("workload",)),
        ("sts:SourceIdentity", "string", ("consumer-evaluation-*",)),
    )


def test_simulation_plan_uses_log_stream_resource_shape_for_stream_writes() -> None:
    group_resource = "arn:aws:logs:*:*:log-group:/example-agent/*"
    role = RoleSpec(
        name="runtime",
        assumed_by="bedrock-agentcore.amazonaws.com",
        description="runtime",
        policy_statements=[
            {
                "Sid": "Logs",
                "Effect": "Allow",
                "Action": [
                    "logs:CreateLogGroup",
                    "logs:CreateLogStream",
                    "logs:PutLogEvents",
                    "logs:DescribeLogStreams",
                ],
                "Resource": group_resource,
            }
        ],
    )

    plan = simulation_plan_for_role(role)

    assert [(request.actions, request.resources) for request in plan.requests] == [
        (
            ("logs:CreateLogGroup", "logs:DescribeLogStreams"),
            (group_resource,),
        ),
        (
            ("logs:CreateLogStream", "logs:PutLogEvents"),
            (f"{group_resource}:*",),
        ),
    ]


def test_simulation_plan_proves_string_not_equals_guardrail_deny() -> None:
    guardrail_arn = "arn:aws:bedrock:us-west-2:123456789012:guardrail/example:1"
    role = RoleSpec(
        name="runtime",
        assumed_by="bedrock-agentcore.amazonaws.com",
        description="runtime",
        policy_statements=[
            {
                "Sid": "InvokeModel",
                "Effect": "Allow",
                "Action": "bedrock:InvokeModel",
                "Resource": "*",
            },
            {
                "Sid": "RequireGuardrail",
                "Effect": "Deny",
                "Action": "bedrock:InvokeModel",
                "Resource": "*",
                "Condition": {
                    "StringNotEquals": {
                        "bedrock:GuardrailIdentifier": guardrail_arn,
                    }
                },
            },
        ],
    )

    plan = simulation_plan_for_role(role)

    assert plan.requests[0].context_entries == (
        ("bedrock:GuardrailIdentifier", "string", (guardrail_arn,)),
    )
    assert plan.expected[0].decision is PolicySimulationDecision.ALLOWED
    assert plan.requests[1].context_entries == (
        (
            "bedrock:GuardrailIdentifier",
            "string",
            ("agentic-iam-deny-canary",),
        ),
    )
    assert plan.expected[1].decision is PolicySimulationDecision.EXPLICIT_DENY


def test_boundary_absence_preserves_external_boundary_and_explicit_removal_requires_ownership() -> (
    None
):
    external = "arn:aws:iam::123456789012:policy/external-boundary"
    observed = RoleSnapshot(
        name="runtime",
        arn="arn:aws:iam::123456789012:role/runtime",
        trust_policy=trust_policy(
            "bedrock-agentcore.amazonaws.com",
            source_account="123456789012",
        ),
        inline_policies=(
            (
                "runtime-inline",
                {
                    "Version": "2012-10-17",
                    "Statement": [_statement()],
                },
            ),
        ),
        description="runtime",
        permissions_boundary_arn=external,
    )
    preserve = RoleSpec(
        name="runtime",
        assumed_by="bedrock-agentcore.amazonaws.com",
        description="runtime",
        policy_statements=[_statement()],
    )
    blocked_remove = RoleSpec(
        name="runtime",
        assumed_by="bedrock-agentcore.amazonaws.com",
        description="runtime",
        policy_statements=[_statement()],
        owned_permissions_boundary_arns=("arn:aws:iam::123456789012:policy/different-boundary",),
        remove_owned_permissions_boundary=True,
    )

    preserve_plan = plan_role(preserve, observed, source_account="123456789012")
    blocked_plan = plan_role(blocked_remove, observed, source_account="123456789012")

    assert not any(
        change.kind.value == "update_permissions_boundary" for change in preserve_plan.changes
    )
    assert {item.code for item in blocked_plan.findings} == {"iam.permissions_boundary_not_owned"}


def test_trust_contract_models_federation_source_identity_and_transitive_tags() -> None:
    document = trust_policy(
        "arn:aws:iam::123456789012:oidc-provider/idp.example",
        principal_type=TrustPrincipalType.FEDERATED,
        actions=(
            TrustAction.ASSUME_ROLE_WITH_WEB_IDENTITY,
            TrustAction.SET_SOURCE_IDENTITY,
            TrustAction.TAG_SESSION,
        ),
        require_source_identity=True,
        source_identity_pattern="opaque-*",
        allowed_session_tag_keys=("agentic:tenant_ref",),
        transitive_session_tag_keys=("agentic:tenant_ref",),
    )

    statement = document["Statement"][0]
    assert statement["Action"] == [
        "sts:AssumeRoleWithWebIdentity",
        "sts:SetSourceIdentity",
        "sts:TagSession",
    ]
    assert statement["Condition"]["Null"]["sts:SourceIdentity"] == "false"
    assert statement["Condition"]["StringLike"]["sts:SourceIdentity"] == "opaque-*"
    assert statement["Condition"]["Null"]["aws:TagKeys"] == "false"
    assert statement["Condition"]["ForAllValues:StringEquals"]["sts:TransitiveTagKeys"] == [
        "agentic:tenant_ref"
    ]


def test_service_trust_binds_source_account_and_service_specific_source_arn() -> None:
    document = trust_policy(
        "codebuild.amazonaws.com",
        source_account="123456789012",
        source_arn_patterns=("arn:aws:codebuild:*:{account_id}:project/example-agent-*",),
    )

    condition = document["Statement"][0]["Condition"]
    assert condition["StringEquals"]["aws:SourceAccount"] == "123456789012"
    assert condition["ArnLike"]["aws:SourceArn"] == [
        "arn:aws:codebuild:*:123456789012:project/example-agent-*"
    ]


def test_identity_adapter_creates_real_sts_source_identity_request() -> None:
    identity = IdentitySessionEvidence(
        source_identity_ref="opaque-user-42",
        session_tags=(
            ("agentic:workload_ref", "opaque-workload"),
            ("agentic:release_ref", "release-1"),
            ("agentic:environment", "prod"),
            ("agentic:security_domain", "consumer"),
        ),
    )

    request = assume_role_request_from_identity(
        role_arn="arn:aws:iam::123456789012:role/attributed-caller",
        session_name="consumer-session",
        identity=identity,
    )

    assert request.source_identity == "opaque-user-42"
    assert request.transitive_tag_keys == (
        "agentic:workload_ref",
        "agentic:release_ref",
        "agentic:environment",
        "agentic:security_domain",
    )


@shaped("iam")
class _CreateIam:
    exceptions = SimpleNamespace(
        NoSuchEntityException=type("NoSuchEntity", (Exception,), {}),
        EntityAlreadyExistsException=type("Exists", (Exception,), {}),
        LimitExceededException=type("Limit", (Exception,), {}),
    )

    def __init__(self) -> None:
        self.created = None
        self.inline = None
        self.attached: list[str] = []

    def create_role(self, **kwargs):
        self.created = kwargs
        return {"Role": {"Arn": "arn:aws:iam::123456789012:role/runtime"}}

    def put_role_policy(self, **kwargs):
        self.inline = kwargs

    def attach_role_policy(self, **kwargs):
        self.attached.append(kwargs["PolicyArn"])


@shaped("sts")
class _Sts:
    def __init__(self) -> None:
        self.assume = None

    def get_caller_identity(self):
        return {"Account": "123456789012"}

    def assume_role(self, **kwargs):
        self.assume = kwargs
        return {
            "Credentials": {
                "AccessKeyId": "AKIAEXAMPLE",
                "SecretAccessKey": "secret",
                "SessionToken": "token",
                "Expiration": "later",
            },
            "AssumedRoleUser": {
                "Arn": "arn:aws:sts::123456789012:assumed-role/runtime/session",
            },
        }


def test_provider_sets_boundary_at_create_and_issues_attributed_sts_session() -> None:
    iam = _CreateIam()
    sts = _Sts()
    provider = AwsIamProvider(iam_client=iam, sts_client=sts)
    managed = "arn:aws:iam::123456789012:policy/runtime-observed"
    role = RoleSpec(
        name="runtime",
        assumed_by="bedrock-agentcore.amazonaws.com",
        description="runtime",
        policy_statements=[_statement()],
        permissions_boundary_arn="arn:aws:iam::123456789012:policy/runtime-boundary",
        owned_permissions_boundary_arns=("arn:aws:iam::123456789012:policy/runtime-boundary",),
        managed_policy_arns=(managed,),
        owned_managed_policy_arns=(managed,),
    )

    provider.upsert_role(role, source_account="123456789012")
    session = provider.assume_role_session(
        AssumeRoleSessionRequest(
            role_arn="arn:aws:iam::123456789012:role/runtime",
            session_name="runtime-session",
            source_identity="opaque-user-42",
            session_tags=(("agentic:tenant_ref", "opaque-tenant"),),
            transitive_tag_keys=("agentic:tenant_ref",),
        )
    )

    assert iam.created["PermissionsBoundary"].endswith("runtime-boundary")
    assert iam.attached == [managed]
    assert sts.assume["SourceIdentity"] == "opaque-user-42"
    assert sts.assume["TransitiveTagKeys"] == ["agentic:tenant_ref"]
    assert session.assumed_role_arn.startswith("arn:aws:sts::")


class _Pages:
    def __init__(self, pages):
        self.pages = pages

    def paginate(self, **_kwargs):
        return _Searchable(self.pages)


class _Searchable(list):
    def search(self, expression):
        if expression == "PolicyNames[]":
            return [item for page in self for item in page.get("PolicyNames", [])]
        raise AssertionError(expression)


@shaped("iam")
class _ExistingIam(_CreateIam):
    def __init__(self) -> None:
        super().__init__()
        self.deleted_inline: list[str] = []
        self.detached: list[str] = []
        self.untagged: list[str] = []
        self.updated_boundary = None
        self.deleted_boundary = False

    def create_role(self, **_kwargs):
        raise self.exceptions.EntityAlreadyExistsException()

    def get_role(self, **_kwargs):
        return {
            "Role": {
                "Arn": "arn:aws:iam::123456789012:role/runtime",
                "AssumeRolePolicyDocument": {"Version": "2012-10-17", "Statement": []},
                "Description": "old",
                "Path": "/",
                "MaxSessionDuration": 3600,
                "PermissionsBoundary": {
                    "PermissionsBoundaryArn": ("arn:aws:iam::123456789012:policy/old-boundary")
                },
            }
        }

    def get_paginator(self, operation):
        return _Pages(
            {
                "list_role_policies": [
                    {
                        "PolicyNames": [
                            "runtime-inline",
                            "runtime-stale",
                            "external-policy",
                        ]
                    }
                ],
                "list_attached_role_policies": [
                    {
                        "AttachedPolicies": [
                            {
                                "PolicyArn": "arn:aws:iam::123456789012:policy/desired",
                                "PolicyName": "desired",
                            },
                            {
                                "PolicyArn": "arn:aws:iam::123456789012:policy/stale",
                                "PolicyName": "stale",
                            },
                            {
                                "PolicyArn": "arn:aws:iam::123456789012:policy/external",
                                "PolicyName": "external",
                            },
                        ]
                    }
                ],
                "list_role_tags": [
                    {
                        "Tags": [
                            {"Key": "agentic:old", "Value": "remove"},
                            {"Key": "external:owner", "Value": "keep"},
                        ]
                    }
                ],
            }[operation]
        )

    def get_role_policy(self, **_kwargs):
        return {"PolicyDocument": {"Version": "2012-10-17", "Statement": []}}

    def update_assume_role_policy(self, **_kwargs):
        return None

    def update_role_description(self, **_kwargs):
        return None

    def update_role(self, **_kwargs):
        return None

    def put_role_permissions_boundary(self, **kwargs):
        self.updated_boundary = kwargs["PermissionsBoundary"]

    def delete_role_permissions_boundary(self, **_kwargs):
        self.deleted_boundary = True

    def tag_role(self, **_kwargs):
        return None

    def untag_role(self, **kwargs):
        self.untagged.extend(kwargs["TagKeys"])

    def delete_role_policy(self, **kwargs):
        self.deleted_inline.append(kwargs["PolicyName"])

    def detach_role_policy(self, **kwargs):
        self.detached.append(kwargs["PolicyArn"])


def test_convergence_removes_only_explicitly_owned_stale_artifacts() -> None:
    iam = _ExistingIam()
    provider = AwsIamProvider(iam_client=iam, sts_client=_Sts())
    desired = "arn:aws:iam::123456789012:policy/desired"
    stale = "arn:aws:iam::123456789012:policy/stale"
    role = RoleSpec(
        name="runtime",
        assumed_by="bedrock-agentcore.amazonaws.com",
        description="runtime",
        policy_statements=[_statement()],
        tags=(("agentic:owner", "platform"),),
        permissions_boundary_arn="arn:aws:iam::123456789012:policy/new-boundary",
        owned_permissions_boundary_arns=(
            "arn:aws:iam::123456789012:policy/old-boundary",
            "arn:aws:iam::123456789012:policy/new-boundary",
        ),
        managed_policy_arns=(desired,),
        owned_managed_policy_arns=(desired, stale),
        owned_inline_policy_prefix="runtime-",
    )

    provider.upsert_role(role, source_account="123456789012")

    assert iam.deleted_inline == ["runtime-stale"]
    assert iam.detached == [stale]
    assert iam.untagged == ["agentic:old"]
    assert iam.updated_boundary.endswith("new-boundary")


def test_provider_preserves_unowned_observed_permissions_boundary_by_default() -> None:
    iam = _ExistingIam()
    provider = AwsIamProvider(iam_client=iam, sts_client=_Sts())
    role = RoleSpec(
        name="runtime",
        assumed_by="bedrock-agentcore.amazonaws.com",
        description="runtime",
        policy_statements=[_statement()],
    )

    provider.upsert_role(role, source_account="123456789012")

    assert iam.updated_boundary is None
    assert iam.deleted_boundary is False


@shaped("accessanalyzer")
class _AccessAnalyzer:
    def __init__(self) -> None:
        self.calls = []

    def get_paginator(self, _operation):
        raise KeyError("no generated paginator")

    def validate_policy(self, **kwargs):
        self.calls.append(kwargs)
        if "nextToken" not in kwargs:
            return {
                "findings": [
                    {
                        "findingType": "WARNING",
                        "issueCode": "MISSING_SID",
                        "locations": [],
                    }
                ],
                "nextToken": "page-2",
            }
        return {"findings": []}


def test_access_analyzer_validation_paginates_and_uses_trust_resource_type() -> None:
    analyzer = _AccessAnalyzer()
    provider = AwsIamProvider(
        iam_client=_CreateIam(),
        sts_client=_Sts(),
        access_analyzer_client=analyzer,
    )

    findings = provider.validate_policy(
        trust_policy("bedrock-agentcore.amazonaws.com", source_account="123456789012"),
        policy_type=AwsPolicyType.TRUST_POLICY,
    )

    assert findings[0].issue_code == "MISSING_SID"
    assert analyzer.calls[0]["policyType"] == "RESOURCE_POLICY"
    assert analyzer.calls[0]["validatePolicyResourceType"] == "AWS::IAM::AssumeRolePolicyDocument"
    assert analyzer.calls[1]["nextToken"] == "page-2"


class _GovernedProvider:
    def __init__(self) -> None:
        self.events: list[str] = []

    def account_id(self):
        return "123456789012"

    def get_role(self, _name):
        return None

    def validate_policy(self, _document, *, policy_type):
        self.events.append(f"validate:{policy_type.value}")
        return ()

    def required_context_keys(self, _documents):
        self.events.append("context")
        return ()

    def simulate_custom(self, request, *, policy_documents):
        self.events.append("simulate-custom")
        return _allowed(request)

    def upsert_role(self, spec, *, source_account):
        self.events.append("upsert")
        return f"arn:aws:iam::{source_account}:role/{spec.name}"

    def simulate(self, request):
        self.events.append("simulate-principal")
        return _allowed(request)

    def restore_role(self, snapshot, *, role_name):
        self.events.append(f"restore:{role_name}:{snapshot is not None}")


def _allowed(request):
    return tuple(
        PolicySimulationEvidence(
            action_ref=action,
            resource_ref=f"sha256:{sha256(resource.encode()).hexdigest()[:16]}",
            decision=PolicySimulationDecision.ALLOWED,
            boundary_allowed=True,
            organizations_allowed=True,
        )
        for action in request.actions
        for resource in request.resources
    )


def test_wildcard_expectation_accepts_one_provider_canonicalized_resource() -> None:
    canonical_resource = "arn:${Partition}:wafv2:${Region}:${Account}:*/*"

    class _CanonicalWildcardProvider(_GovernedProvider):
        def _canonicalized(self, request):
            return tuple(
                PolicySimulationEvidence(
                    action_ref=action,
                    resource_ref=f"sha256:{sha256(canonical_resource.encode()).hexdigest()[:16]}",
                    decision=PolicySimulationDecision.ALLOWED,
                    boundary_allowed=True,
                    organizations_allowed=True,
                )
                for action in request.actions
            )

        def simulate_custom(self, request, *, policy_documents):
            self.events.append("simulate-custom")
            return self._canonicalized(request)

        def simulate(self, request):
            self.events.append("simulate-principal")
            return self._canonicalized(request)

    role = RoleSpec(
        name="monitoring",
        assumed_by="arn:aws:iam::123456789012:root",
        trust_principal_type=TrustPrincipalType.AWS,
        description="monitoring",
        policy_statements=[
            {
                "Sid": "ListWebAcls",
                "Effect": "Allow",
                "Action": "wafv2:ListWebACLs",
                "Resource": "*",
            }
        ],
    )
    service = IamLifecycleService(
        _CanonicalWildcardProvider(),
        profile=IamProfile.production(),
    )

    result = service.apply_role(role, simulation_plan=simulation_plan_for_role(role))

    assert result.role_arn == "arn:aws:iam::123456789012:role/monitoring"


def test_production_lifecycle_runs_validation_pre_simulation_mutation_and_post_simulation() -> None:
    provider = _GovernedProvider()
    role = RoleSpec(
        name="runtime",
        assumed_by="bedrock-agentcore.amazonaws.com",
        description="runtime",
        policy_statements=[_statement()],
    )
    service = IamLifecycleService(provider, profile=IamProfile.production())

    result = service.apply_role(role, simulation_plan=simulation_plan_for_role(role))

    assert result.role_arn is not None
    assert provider.events == [
        "validate:IDENTITY_POLICY",
        "validate:RESOURCE_POLICY",
        "context",
        "simulate-custom",
        "upsert",
        "simulate-principal",
    ]


def test_lifecycle_keeps_distinct_condition_results_for_same_action_and_resource() -> None:
    guardrail_arn = "arn:aws:bedrock:us-west-2:123456789012:guardrail/example:1"
    model_arn = "arn:aws:bedrock:us-west-2:123456789012:inference-profile/example"

    class _ConditionalProvider(_GovernedProvider):
        @staticmethod
        def _decision(request):
            context = {key: values for key, _value_type, values in request.context_entries}
            decision = (
                PolicySimulationDecision.ALLOWED
                if context.get("bedrock:GuardrailIdentifier") == (guardrail_arn,)
                else PolicySimulationDecision.EXPLICIT_DENY
            )
            return tuple(
                PolicySimulationEvidence(
                    action_ref=action,
                    resource_ref=f"sha256:{sha256(resource.encode()).hexdigest()[:16]}",
                    decision=decision,
                    boundary_allowed=True,
                    organizations_allowed=True,
                )
                for action in request.actions
                for resource in request.resources
            )

        def simulate_custom(self, request, *, policy_documents):
            self.events.append("simulate-custom")
            return self._decision(request)

        def simulate(self, request):
            self.events.append("simulate-principal")
            return self._decision(request)

    role = RoleSpec(
        name="runtime",
        assumed_by="bedrock-agentcore.amazonaws.com",
        description="runtime",
        policy_statements=[
            {
                "Sid": "InvokeModel",
                "Effect": "Allow",
                "Action": "bedrock:InvokeModel",
                "Resource": model_arn,
            },
            {
                "Sid": "RequireGuardrail",
                "Effect": "Deny",
                "Action": "bedrock:InvokeModel",
                "Resource": model_arn,
                "Condition": {
                    "StringNotEquals": {
                        "bedrock:GuardrailIdentifier": guardrail_arn,
                    }
                },
            },
        ],
    )
    service = IamLifecycleService(_ConditionalProvider(), profile=IamProfile.production())

    result = service.apply_role(role, simulation_plan=simulation_plan_for_role(role))

    assert result.role_arn == "arn:aws:iam::123456789012:role/runtime"


def test_production_lifecycle_blocks_access_analyzer_warning_before_mutation() -> None:
    class _WarningProvider(_GovernedProvider):
        def validate_policy(self, _document, *, policy_type):
            self.events.append(f"validate:{policy_type.value}")
            return (
                AwsPolicyValidationFinding(
                    finding_type="WARNING",
                    issue_code="MISSING_SID",
                ),
            )

    provider = _WarningProvider()
    role = RoleSpec(
        name="runtime",
        assumed_by="bedrock-agentcore.amazonaws.com",
        description="runtime",
        policy_statements=[_statement()],
    )
    service = IamLifecycleService(provider, profile=IamProfile.production())

    with pytest.raises(IamValidationError, match="access_analyzer.missing_sid"):
        service.apply_role(role, simulation_plan=simulation_plan_for_role(role))

    assert "upsert" not in provider.events


def test_post_mutation_simulation_failure_emits_only_sanitized_error_code() -> None:
    class _DeniedPostProvider(_GovernedProvider):
        def simulate(self, request):
            self.events.append("simulate-principal")
            return tuple(
                PolicySimulationEvidence(
                    action_ref=action,
                    resource_ref=f"sha256:{sha256(resource.encode()).hexdigest()[:16]}",
                    decision=PolicySimulationDecision.IMPLICIT_DENY,
                )
                for action in request.actions
                for resource in request.resources
            )

    evidence = []
    provider = _DeniedPostProvider()
    role = RoleSpec(
        name="runtime",
        assumed_by="bedrock-agentcore.amazonaws.com",
        description="runtime",
        policy_statements=[_statement()],
    )
    service = IamLifecycleService(
        provider,
        profile=IamProfile.production(),
        evidence_hook=evidence.append,
    )

    with pytest.raises(IamValidationError, match="post-mutation"):
        service.apply_role(role, simulation_plan=simulation_plan_for_role(role))

    assert evidence[-1].status is IamOperationStatus.FAILED
    assert evidence[-1].error_code == "simulation-validation"
    assert evidence[-1].role_ref == "runtime"
    assert provider.events[-1] == "restore:runtime:False"


def test_post_mutation_failure_restores_the_complete_observed_pre_image() -> None:
    snapshot = RoleSnapshot(
        name="runtime",
        arn="arn:aws:iam::123456789012:role/runtime",
        trust_policy=trust_policy(
            "bedrock-agentcore.amazonaws.com",
            source_account="123456789012",
        ),
        inline_policies=(
            (
                "runtime-inline",
                {"Version": "2012-10-17", "Statement": [_statement()]},
            ),
        ),
        description="previous",
        maximum_session_seconds=7200,
        tags=(("agentic:owner", "previous"), ("external:owner", "preserve")),
        permissions_boundary_arn=("arn:aws:iam::123456789012:policy/previous-boundary"),
    )

    class _Provider(_GovernedProvider):
        def __init__(self):
            super().__init__()
            self.restored = None

        def get_role(self, _name):
            return snapshot

        def simulate(self, request):
            return tuple(
                PolicySimulationEvidence(
                    action_ref=action,
                    resource_ref=f"sha256:{sha256(resource.encode()).hexdigest()[:16]}",
                    decision=PolicySimulationDecision.IMPLICIT_DENY,
                )
                for action in request.actions
                for resource in request.resources
            )

        def restore_role(self, observed, *, role_name):
            self.restored = (observed, role_name)

    provider = _Provider()
    role = RoleSpec(
        name="runtime",
        assumed_by="bedrock-agentcore.amazonaws.com",
        description="new",
        policy_statements=[_statement()],
    )
    service = IamLifecycleService(provider, profile=IamProfile.production())

    with pytest.raises(IamValidationError, match="post-mutation"):
        service.apply_role(role, simulation_plan=simulation_plan_for_role(role))

    assert provider.restored == (snapshot, "runtime")


def test_custom_simulation_forwards_boundary_and_organization_inputs() -> None:
    class _Paginator:
        def __init__(self):
            self.kwargs = None

        def paginate(self, **kwargs):
            self.kwargs = kwargs
            return [{"EvaluationResults": []}]

    class _Iam:
        def __init__(self):
            self.paginator = _Paginator()

        def get_paginator(self, operation):
            assert operation == "simulate_custom_policy"
            return self.paginator

    iam = _Iam()
    provider = AwsIamProvider(iam_client=iam, sts_client=_Sts())
    boundary = {"Version": "2012-10-17", "Statement": [_statement()]}
    organization = {
        "Version": "2012-10-17",
        "Statement": [{"Effect": "Deny", "Action": "s3:DeleteObject", "Resource": "*"}],
    }
    request = PolicySimulationRequest(
        policy_source_arn=None,
        actions=("s3:GetObject",),
        resources=("arn:aws:s3:::example/object",),
        permissions_boundary_policy_documents=(boundary,),
        ordered_organization_policy_documents=((organization,),),
    )

    provider.simulate_custom(request, policy_documents=(boundary,))

    assert iam.paginator.kwargs is not None
    assert "PermissionsBoundaryPolicyInputList" in iam.paginator.kwargs
    assert iam.paginator.kwargs["OrderedOrganizationPolicyInputList"] == [
        {
            "ServiceControlPolicyInputList": [
                json.dumps(organization),
            ]
        }
    ]


def test_installed_sdk_exposes_required_iam_and_agentcore_shapes() -> None:
    session = Session()
    iam = session.get_service_model("iam")
    sts = session.get_service_model("sts")
    analyzer = session.get_service_model("accessanalyzer")
    agentcore = session.get_service_model("bedrock-agentcore-control")

    assert "PermissionsBoundary" in iam.operation_model("CreateRole").input_shape.members
    assert "PolicyInputList" in iam.operation_model("SimulateCustomPolicy").input_shape.members
    assert (
        "PermissionsBoundaryPolicyInputList"
        in iam.operation_model("SimulateCustomPolicy").input_shape.members
    )
    assert (
        "OrderedOrganizationPolicyInputList"
        in iam.operation_model("SimulateCustomPolicy").input_shape.members
    )
    assert "SourceIdentity" in sts.operation_model("AssumeRole").input_shape.members
    assert "Tags" in sts.operation_model("AssumeRole").input_shape.members
    assert (
        sts.operation_model("AssumeRole").input_shape.members["SourceIdentity"].metadata["max"]
        == 64
    )
    outbound = sts.operation_model("GetWebIdentityToken").input_shape.members
    assert {"Audience", "DurationSeconds", "SigningAlgorithm", "Tags"} <= outbound.keys()
    assert {
        "EnableOutboundWebIdentityFederation",
        "GetOutboundWebIdentityFederationInfo",
    } <= set(iam.operation_names)
    assert "nextToken" in analyzer.operation_model("ValidatePolicy").input_shape.members
    authorizer = agentcore.operation_model("CreateGateway").input_shape.members["authorizerType"]
    assert "AUTHENTICATE_ONLY" in authorizer.enum


def test_source_identity_issuance_matches_sts_limit_while_trust_glob_allows_256() -> None:
    RoleSpec(
        name="runtime",
        assumed_by="bedrock-agentcore.amazonaws.com",
        description="runtime",
        policy_statements=[_statement()],
        trust_actions=(TrustAction.ASSUME_ROLE, TrustAction.SET_SOURCE_IDENTITY),
        require_source_identity=True,
        source_identity_pattern="x" * 256,
    )
    with pytest.raises(ValueError, match="2-64"):
        AssumeRoleSessionRequest(
            role_arn="arn:aws:iam::123456789012:role/runtime",
            session_name="runtime",
            source_identity="x" * 65,
        )


def test_gateway_identity_configuration_fails_closed() -> None:
    with pytest.raises(ValueError, match="attributed STS caller-role ARN"):
        BaseGatewayConfig(
            enabled=True,
            rate_limit_user_dimension="$.context.iam.sourceIdentity",
        )
    with pytest.raises(ValueError, match="requires a request interceptor"):
        BaseGatewayConfig(
            enabled=True,
            iam_authorizer_mode="AUTHENTICATE_ONLY",
            policy_engine_arn="arn:aws:bedrock-agentcore:us-west-2:123:policy-engine/example",
            policy_engine_mode="LOG_ONLY",
        )

    with pytest.raises(ValueError, match="cannot use typed native Cedar"):
        BaseGatewayConfig(
            enabled=True,
            iam_authorizer_mode="AUTHENTICATE_ONLY",
            policy_engine_arn="arn:aws:bedrock-agentcore:us-west-2:123:policy-engine/example",
            policy_engine_mode="ENFORCE",
            request_interceptor_arn="arn:aws:lambda:us-west-2:123:function:authorize",
        )

    configured = BaseGatewayConfig(
        enabled=True,
        iam_authorizer_mode="AUTHENTICATE_ONLY",
        request_interceptor_arn="arn:aws:lambda:us-west-2:123:function:authorize",
        authorization_boundary_ref="interceptor:gateway-authorization@v1",
    )
    assert configured.iam_authorizer_mode == "AUTHENTICATE_ONLY"
    with pytest.raises(ValueError, match="does not select"):
        CedarPrincipalType.from_gateway_authorizer("AUTHENTICATE_ONLY")


def test_policy_document_serializes_after_deep_freeze() -> None:
    role = RoleSpec(
        name="runtime",
        assumed_by="bedrock-agentcore.amazonaws.com",
        description="runtime",
        policy_statements=[_statement()],
    )

    payload = json.dumps({"Statement": [dict(role.policy_statements[0])]})

    assert "s3:GetObject" in payload
