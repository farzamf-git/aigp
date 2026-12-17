"""Offline security checks for reusable managed RAG delivery."""

from __future__ import annotations

from pathlib import Path

import pytest
import yaml

from agentic_harness_delivery.deployment.rag import (
    ManagedRagStackSpec,
    gateway_retrieve_policy,
    knowledge_base_encryption_policy,
    knowledge_base_source_policy,
    knowledge_base_trust_policy,
    managed_rag_template_path,
)

ROOT = Path(__file__).parents[3]
TEMPLATE = ROOT / "infra" / "cloudformation" / "rag" / "managed-knowledge-base.yaml"


class _Loader(yaml.SafeLoader):
    pass


def _construct(loader, _suffix, node):
    if isinstance(node, yaml.ScalarNode):
        return loader.construct_scalar(node)
    if isinstance(node, yaml.SequenceNode):
        return loader.construct_sequence(node)
    return loader.construct_mapping(node)


_Loader.add_multi_constructor("!", _construct)


def _template() -> dict:
    return yaml.load(TEMPLATE.read_text(encoding="utf-8"), Loader=_Loader)


def test_stack_spec_is_application_neutral_and_acl_fails_closed() -> None:
    spec = ManagedRagStackSpec(
        application_id="example-app",
        environment="production",
    )

    assert spec.cloudformation_parameters()["ApplicationId"] == "example-app"
    assert spec.cloudformation_parameters()["AclEnabled"] == "false"

    with pytest.raises(ValueError, match="configured together"):
        ManagedRagStackSpec(
            application_id="example-app",
            environment="production",
            acl_enabled=True,
        )


def test_template_resolves_from_a_source_checkout() -> None:
    with managed_rag_template_path() as path:
        assert path.read_text(encoding="utf-8") == TEMPLATE.read_text(encoding="utf-8")


def test_template_uses_managed_kb_secure_stateful_defaults() -> None:
    template = _template()
    resources = template["Resources"]

    assert resources["KnowledgeBase"]["Properties"]["KnowledgeBaseConfiguration"]["Type"] == (
        "MANAGED"
    )
    connector = resources["SourceDataSource"]["Properties"]["DataSourceConfiguration"]
    assert connector["Type"] == "MANAGED_KNOWLEDGE_BASE_CONNECTOR"
    assert (
        "ServerSideEncryptionConfiguration"
        not in resources["SourceDataSource"]["Properties"]
    )
    assert "StorageConfiguration" not in resources["KnowledgeBase"]["Properties"]
    bucket = resources["SourceBucket"]
    assert bucket["DeletionPolicy"] == "Retain"
    assert bucket["UpdateReplacePolicy"] == "Retain"
    assert bucket["Properties"]["VersioningConfiguration"]["Status"] == "Enabled"
    assert bucket["Properties"]["PublicAccessBlockConfiguration"] == {
        "BlockPublicAcls": True,
        "BlockPublicPolicy": True,
        "IgnorePublicAcls": True,
        "RestrictPublicBuckets": True,
    }
    encryption = bucket["Properties"]["BucketEncryption"][
        "ServerSideEncryptionConfiguration"
    ][0]
    assert encryption["ServerSideEncryptionByDefault"]["SSEAlgorithm"] == "aws:kms"
    assert resources["RagEncryptionKey"]["Properties"]["EnableKeyRotation"] is True
    assert resources["RagEncryptionKey"]["DeletionPolicy"] == "Retain"
    assert resources["SourceBucketPolicy"]["Properties"]["PolicyDocument"]["Statement"][0][
        "Condition"
    ] == {"Bool": {"aws:SecureTransport": "false"}}


def test_template_has_confused_deputy_and_prefix_scoped_source_role() -> None:
    role = _template()["Resources"]["KnowledgeBaseServiceRole"]["Properties"]
    trust = role["AssumeRolePolicyDocument"]["Statement"][0]
    condition = trust["Condition"]

    assert condition["StringEquals"]["aws:SourceAccount"] == "AWS::AccountId"
    assert "knowledge-base/*" in condition["ArnLike"]["aws:SourceArn"]
    statements = role["Policies"][0]["PolicyDocument"]["Statement"]
    assert all(statement["Resource"] != "*" for statement in statements)
    assert statements[0]["Condition"]["StringLike"]["s3:prefix"] == [
        "${SourcePrefix}*",
        "${MetadataPrefix}*",
    ]


def test_iam_fragments_scope_retrieval_sources_and_service_trust() -> None:
    account = "123456789012"
    trust = knowledge_base_trust_policy(account_id=account, region="us-west-2")
    trust_statement = trust["Statement"][0]
    assert trust_statement["Condition"]["StringEquals"]["aws:SourceAccount"] == account
    assert trust_statement["Condition"]["ArnLike"]["aws:SourceArn"].endswith(
        ":knowledge-base/*"
    )

    source = knowledge_base_source_policy(
        bucket_arn="arn:aws:s3:::example-source",
        source_prefix="published/",
        metadata_prefix="metadata/",
        region="us-west-2",
        kms_key_arn=(
            "arn:aws:kms:us-west-2:123456789012:key/"
            "00000000-0000-0000-0000-000000000001"
        ),
    )
    assert source["Statement"][0]["Condition"]["StringLike"]["s3:prefix"] == [
        "published/*",
        "metadata/*",
    ]
    assert all(statement["Resource"] != "*" for statement in source["Statement"])
    assert source["Statement"][2]["Condition"] == {
        "StringEquals": {"kms:ViaService": "s3.us-west-2.amazonaws.com"}
    }

    knowledge_encryption = knowledge_base_encryption_policy(
        kms_key_arn=(
            "arn:aws:kms:us-west-2:123456789012:key/"
            "00000000-0000-0000-0000-000000000002"
        )
    )
    assert knowledge_encryption["Statement"][0]["Action"] == [
        "kms:Decrypt",
        "kms:DescribeKey",
        "kms:GenerateDataKey",
    ]

    retrieval = gateway_retrieve_policy(
        knowledge_base_arn=(
            "arn:aws:bedrock:us-west-2:123456789012:knowledge-base/ABCDEFGHIJ"
        ),
        encryption_key_arn=(
            "arn:aws:kms:us-west-2:123456789012:key/"
            "00000000-0000-0000-0000-000000000003"
        ),
    )
    assert retrieval["Statement"] == [
        {
            "Sid": "RetrieveFromBoundKnowledgeBase",
            "Effect": "Allow",
            "Action": [
                "bedrock:GetKnowledgeBase",
                "bedrock:Retrieve",
            ],
            "Resource": (
                "arn:aws:bedrock:us-west-2:123456789012:knowledge-base/ABCDEFGHIJ"
            ),
        }
        ,
        {
            "Sid": "DecryptBoundKnowledgeBaseKey",
            "Effect": "Allow",
            "Action": [
                "kms:Decrypt",
                "kms:DescribeKey",
            ],
            "Resource": (
                "arn:aws:kms:us-west-2:123456789012:key/"
                "00000000-0000-0000-0000-000000000003"
            ),
        },
    ]


def test_iam_fragments_support_aws_partitions_without_weakening_scope() -> None:
    trust = knowledge_base_trust_policy(
        account_id="123456789012",
        region="cn-north-1",
        partition="aws-cn",
        url_suffix="amazonaws.com.cn",
    )
    statement = trust["Statement"][0]
    assert statement["Principal"] == {"Service": "bedrock.amazonaws.com.cn"}
    assert statement["Condition"]["ArnLike"]["aws:SourceArn"] == (
        "arn:aws-cn:bedrock:cn-north-1:123456789012:knowledge-base/*"
    )

    source = knowledge_base_source_policy(
        bucket_arn="arn:aws-cn:s3:::example-source",
        source_prefix="documents/",
        metadata_prefix="metadata/",
        kms_key_arn=(
            "arn:aws-cn:kms:cn-north-1:123456789012:key/"
            "11111111-2222-3333-4444-555555555555"
        ),
        region="cn-north-1",
        url_suffix="amazonaws.com.cn",
    )
    assert source["Statement"][2]["Condition"] == {
        "StringEquals": {"kms:ViaService": "s3.cn-north-1.amazonaws.com.cn"}
    }
