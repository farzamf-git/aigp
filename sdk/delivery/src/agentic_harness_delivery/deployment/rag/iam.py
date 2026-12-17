"""Least-privilege IAM fragments for managed RAG delivery."""

from __future__ import annotations

import re
from typing import Any

_AWS_PARTITIONS = frozenset({"aws", "aws-cn", "aws-us-gov"})


def knowledge_base_trust_policy(
    *,
    account_id: str,
    region: str,
    partition: str = "aws",
    url_suffix: str = "amazonaws.com",
) -> dict[str, Any]:
    """Trust Bedrock with source-account and source-ARN confused-deputy controls."""

    _account(account_id)
    _region(region)
    _partition(partition)
    _url_suffix(url_suffix)
    return {
        "Version": "2012-10-17",
        "Statement": [
            {
                "Effect": "Allow",
                "Principal": {"Service": f"bedrock.{url_suffix}"},
                "Action": "sts:AssumeRole",
                "Condition": {
                    "StringEquals": {"aws:SourceAccount": account_id},
                    "ArnLike": {
                        "aws:SourceArn": (
                            f"arn:{partition}:bedrock:{region}:{account_id}:knowledge-base/*"
                        )
                    },
                },
            }
        ],
    }


def knowledge_base_source_policy(
    *,
    bucket_arn: str,
    source_prefix: str,
    metadata_prefix: str,
    kms_key_arn: str,
    region: str,
    url_suffix: str = "amazonaws.com",
) -> dict[str, Any]:
    """Allow one service role to read only approved source prefixes."""

    _arn(bucket_arn, service="s3")
    _arn(kms_key_arn, service="kms")
    _region(region)
    _url_suffix(url_suffix)
    prefixes = tuple(dict.fromkeys((source_prefix, metadata_prefix)))
    if any(not prefix or prefix.startswith("/") or not prefix.endswith("/") for prefix in prefixes):
        raise ValueError("source prefixes must be relative and end in '/'")
    return {
        "Version": "2012-10-17",
        "Statement": [
            {
                "Sid": "ListApprovedPrefixes",
                "Effect": "Allow",
                "Action": "s3:ListBucket",
                "Resource": bucket_arn,
                "Condition": {
                    "StringLike": {
                        "s3:prefix": [f"{prefix}*" for prefix in prefixes],
                    }
                },
            },
            {
                "Sid": "ReadApprovedObjects",
                "Effect": "Allow",
                "Action": ["s3:GetObject", "s3:GetObjectVersion"],
                "Resource": [f"{bucket_arn}/{prefix}*" for prefix in prefixes],
            },
            {
                "Sid": "DecryptSourceObjects",
                "Effect": "Allow",
                "Action": ["kms:Decrypt", "kms:DescribeKey"],
                "Resource": kms_key_arn,
                "Condition": {
                    "StringEquals": {
                        "kms:ViaService": f"s3.{region}.{url_suffix}",
                    }
                },
            },
        ],
    }


def knowledge_base_encryption_policy(*, kms_key_arn: str) -> dict[str, Any]:
    """Allow managed Knowledge Base transient and indexed data encryption."""

    _arn(kms_key_arn, service="kms")
    return {
        "Version": "2012-10-17",
        "Statement": [
            {
                "Sid": "EncryptManagedKnowledgeBaseData",
                "Effect": "Allow",
                "Action": [
                    "kms:Decrypt",
                    "kms:DescribeKey",
                    "kms:GenerateDataKey",
                ],
                "Resource": kms_key_arn,
            }
        ],
    }


def gateway_retrieve_policy(
    *,
    knowledge_base_arn: str,
    encryption_key_arn: str | None = None,
) -> dict[str, Any]:
    """Allow Gateway validation and retrieval on exactly one Knowledge Base."""

    _arn(knowledge_base_arn, service="bedrock")
    if encryption_key_arn is not None:
        _arn(encryption_key_arn, service="kms")
    statements: list[dict[str, Any]] = [
        {
            "Sid": "RetrieveFromBoundKnowledgeBase",
            "Effect": "Allow",
            "Action": [
                "bedrock:GetKnowledgeBase",
                "bedrock:Retrieve",
            ],
            "Resource": knowledge_base_arn,
        }
    ]
    if encryption_key_arn is not None:
        statements.append(
            {
                "Sid": "DecryptBoundKnowledgeBaseKey",
                "Effect": "Allow",
                "Action": [
                    "kms:Decrypt",
                    "kms:DescribeKey",
                ],
                "Resource": encryption_key_arn,
            }
        )
    return {
        "Version": "2012-10-17",
        "Statement": statements,
    }


def deployment_management_policy(
    *,
    knowledge_base_arn: str,
    data_source_arn: str,
    service_role_arn: str,
    url_suffix: str = "amazonaws.com",
) -> dict[str, Any]:
    """Manage existing exact RAG resources and pass only the service role.

    Creation-time permissions are intentionally separate because AWS actions
    that do not support resource-level scoping require a reviewed deployment
    role policy with request-tag conditions.
    """

    _arn(knowledge_base_arn, service="bedrock")
    _arn(data_source_arn, service="bedrock")
    _arn(service_role_arn, service="iam")
    _url_suffix(url_suffix)
    return {
        "Version": "2012-10-17",
        "Statement": [
            {
                "Sid": "ManageBoundKnowledgeBase",
                "Effect": "Allow",
                "Action": [
                    "bedrock:GetKnowledgeBase",
                    "bedrock:UpdateKnowledgeBase",
                    "bedrock:DeleteKnowledgeBase",
                ],
                "Resource": knowledge_base_arn,
            },
            {
                "Sid": "ManageBoundDataSource",
                "Effect": "Allow",
                "Action": [
                    "bedrock:GetDataSource",
                    "bedrock:UpdateDataSource",
                    "bedrock:DeleteDataSource",
                    "bedrock:StartIngestionJob",
                    "bedrock:GetIngestionJob",
                    "bedrock:ListIngestionJobs",
                ],
                "Resource": [knowledge_base_arn, data_source_arn],
            },
            {
                "Sid": "PassBoundKnowledgeBaseRole",
                "Effect": "Allow",
                "Action": "iam:PassRole",
                "Resource": service_role_arn,
                "Condition": {
                    "StringEquals": {
                        "iam:PassedToService": f"bedrock.{url_suffix}"
                    }
                },
            },
        ],
    }


def _account(value: str) -> None:
    if len(value) != 12 or not value.isdigit():
        raise ValueError("account_id must contain 12 digits")


def _region(value: str) -> None:
    if not value or ":" in value or "/" in value:
        raise ValueError("region is invalid")


def _partition(value: str) -> None:
    if value not in _AWS_PARTITIONS:
        raise ValueError("partition is invalid")


def _url_suffix(value: str) -> None:
    if not re.fullmatch(r"[a-z0-9.-]+", value) or value.startswith((".", "-")):
        raise ValueError("url_suffix is invalid")


def _arn(value: str, *, service: str) -> None:
    parts = value.split(":", 5)
    if (
        len(parts) != 6
        or parts[0] != "arn"
        or parts[1] not in _AWS_PARTITIONS
        or parts[2] != service
    ):
        raise ValueError(f"expected an AWS {service} ARN")
