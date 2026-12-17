"""Focused tests for the injected AWS IAM provider."""

from hashlib import sha256
from types import SimpleNamespace

from agentic_harness_delivery.iam import (
    AwsIamProvider,
    PolicySimulationDecision,
    PolicySimulationRequest,
)
from agentic_harness_testing.aws_shapes import shaped


class _MissingRole(Exception):
    pass


class _ExistingRole(Exception):
    pass


class _LimitExceeded(Exception):
    pass


class _Pages:
    def __init__(self, pages):
        self._pages = pages

    def paginate(self, **_kwargs):
        return _SearchablePages(self._pages)


class _SearchablePages(list):
    def search(self, expression):
        if expression == "PolicyNames[]":
            return [name for page in self for name in page.get("PolicyNames", [])]
        raise AssertionError(expression)


@shaped("iam")
class _Iam:
    exceptions = SimpleNamespace(
        NoSuchEntityException=_MissingRole,
        EntityAlreadyExistsException=_ExistingRole,
        LimitExceededException=_LimitExceeded,
    )

    def get_role(self, **_kwargs):
        return {
            "Role": {
                "RoleName": "runtime",
                "Arn": "arn:aws:iam::123456789012:role/runtime",
                "AssumeRolePolicyDocument": {"Version": "2012-10-17", "Statement": []},
                "Description": "runtime",
                "Path": "/",
                "MaxSessionDuration": 3600,
            }
        }

    def get_paginator(self, operation):
        pages = {
            "list_role_policies": [{"PolicyNames": ["runtime-inline"]}],
            "list_attached_role_policies": [
                {
                    "AttachedPolicies": [
                        {
                            "PolicyName": "ReadOnlyAccess",
                            "PolicyArn": "arn:aws:iam::aws:policy/ReadOnlyAccess",
                        }
                    ]
                }
            ],
            "list_role_tags": [{"Tags": [{"Key": "agentic:owner", "Value": "platform"}]}],
            "simulate_principal_policy": [
                {
                    "EvaluationResults": [
                        {
                            "EvalActionName": "bedrock:InvokeModel",
                            "EvalResourceName": "arn:aws:bedrock:*::foundation-model/example",
                            "EvalDecision": "allowed",
                            "MissingContextValues": [],
                            "PermissionsBoundaryDecisionDetail": {
                                "AllowedByPermissionsBoundary": True
                            },
                            "OrganizationsDecisionDetail": {"AllowedByOrganizations": True},
                            "ResourceSpecificResults": [
                                {
                                    "EvalResourceName": (
                                        "arn:aws:bedrock:us-west-2::foundation-model/example"
                                    ),
                                    "EvalResourceDecision": "allowed",
                                    "MissingContextValues": [],
                                    "PermissionsBoundaryDecisionDetail": {
                                        "AllowedByPermissionsBoundary": True
                                    },
                                }
                            ],
                        }
                    ]
                }
            ],
        }[operation]
        return _Pages(pages)

    def get_role_policy(self, **_kwargs):
        return {
            "PolicyDocument": {
                "Version": "2012-10-17",
                "Statement": [],
            }
        }


@shaped("sts")
class _Sts:
    def get_caller_identity(self):
        return {"Account": "123456789012"}


def test_provider_reads_complete_role_state_with_paginators() -> None:
    provider = AwsIamProvider(iam_client=_Iam(), sts_client=_Sts())

    role = provider.get_role("runtime")

    assert role is not None
    assert role.arn.endswith(":role/runtime")
    assert role.inline_policies[0][0] == "runtime-inline"
    assert role.managed_policies[0].name == "ReadOnlyAccess"
    assert role.tags == (("agentic:owner", "platform"),)


def test_provider_normalizes_simulation_boundary_and_organizations_evidence() -> None:
    provider = AwsIamProvider(iam_client=_Iam(), sts_client=_Sts())

    evidence = provider.simulate(
        PolicySimulationRequest(
            policy_source_arn="arn:aws:iam::123456789012:role/runtime",
            actions=("bedrock:InvokeModel",),
            resources=("arn:aws:bedrock:*::foundation-model/example",),
        )
    )

    assert evidence[0].decision is PolicySimulationDecision.ALLOWED
    assert evidence[0].boundary_allowed is True
    assert evidence[0].organizations_allowed is True
    resource = "arn:aws:bedrock:us-west-2::foundation-model/example"
    assert evidence[0].resource_ref == (f"sha256:{sha256(resource.encode()).hexdigest()[:16]}")
