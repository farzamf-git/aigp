"""BLD-1: the three Access Analyzer custom policy checks on the IAM provider (botocore Stubber, no network)."""

from __future__ import annotations

import json

import boto3
import pytest
from botocore.stub import ANY, Stubber

from agentic_harness_delivery.iam import AwsIamProvider, AwsPolicyType, IamProviderError

POLICY = {"Version": "2012-10-17", "Statement": [{"Effect": "Allow", "Action": "s3:GetObject", "Resource": "*"}]}


@pytest.fixture
def analyzer():
    client = boto3.client(
        "accessanalyzer", region_name="us-west-2", aws_access_key_id="test", aws_secret_access_key="test"
    )
    with Stubber(client) as stubber:
        yield client, stubber
        stubber.assert_no_pending_responses()


def _provider(client) -> AwsIamProvider:
    return AwsIamProvider(iam_client=object(), sts_client=object(), access_analyzer_client=client)


def test_check_no_new_access_sends_both_documents_and_passes_on_pass(analyzer):
    client, stubber = analyzer
    stubber.add_response(
        "check_no_new_access",
        {"result": "PASS", "message": "ok"},
        {"newPolicyDocument": json.dumps(POLICY), "existingPolicyDocument": json.dumps(POLICY), "policyType": "IDENTITY_POLICY"},
    )
    result = _provider(client).check_no_new_access(POLICY, existing_document=POLICY, policy_type=AwsPolicyType.IDENTITY_POLICY)
    assert result.passed and result.reasons == ()


def test_check_access_not_granted_chunks_actions_by_100_and_collects_reasons(analyzer):
    client, stubber = analyzer
    actions = tuple(f"s3:Action{index}" for index in range(150))
    stubber.add_response("check_access_not_granted", {"result": "PASS"},
                         {"policyDocument": ANY, "access": [{"actions": list(actions[:100])}], "policyType": "IDENTITY_POLICY"})
    stubber.add_response("check_access_not_granted",
                         {"result": "FAIL", "message": "granted", "reasons": [{"description": "grants s3:Action120", "statementIndex": 0}]},
                         {"policyDocument": ANY, "access": [{"actions": list(actions[100:])}], "policyType": "IDENTITY_POLICY"})
    result = _provider(client).check_access_not_granted(POLICY, actions=actions, policy_type=AwsPolicyType.IDENTITY_POLICY)
    assert not result.passed
    assert result.reasons == ("grants s3:Action120",)


def test_check_no_public_access_names_the_resource_type(analyzer):
    client, stubber = analyzer
    stubber.add_response("check_no_public_access", {"result": "FAIL", "message": "public"},
                         {"policyDocument": ANY, "resourceType": "AWS::KMS::Key"})
    result = _provider(client).check_no_public_access(POLICY, resource_type="AWS::KMS::Key")
    assert not result.passed and result.reasons == ("public",)  # FAIL without reasons keeps the message


def test_anything_but_pass_fails_closed(analyzer):
    client, stubber = analyzer
    stubber.add_response("check_no_public_access", {"result": "FAIL", "message": ""},
                         {"policyDocument": ANY, "resourceType": "AWS::IAM::AssumeRolePolicyDocument"})
    result = _provider(client).check_no_public_access(POLICY, resource_type="AWS::IAM::AssumeRolePolicyDocument")
    assert not result.passed and result.reasons


def test_aws_errors_pass_through_with_their_code(analyzer):
    client, stubber = analyzer
    stubber.add_client_error("check_access_not_granted", service_error_code="AccessDeniedException", http_status_code=403)
    with pytest.raises(IamProviderError) as raised:
        _provider(client).check_access_not_granted(POLICY, actions=("iam:CreateUser",), policy_type=AwsPolicyType.IDENTITY_POLICY)
    assert raised.value.error_code == "AccessDeniedException"


def test_missing_client_or_empty_actions_fail_closed():
    provider = AwsIamProvider(iam_client=object(), sts_client=object())
    with pytest.raises(IamProviderError, match="not configured"):
        provider.check_no_public_access(POLICY, resource_type="AWS::KMS::Key")
    with pytest.raises(IamProviderError, match="at least one denied action"):
        provider.check_access_not_granted(POLICY, actions=(), policy_type=AwsPolicyType.IDENTITY_POLICY)
