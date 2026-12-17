"""Immutable lifecycle inventory owned by the Evaluation capability."""

from __future__ import annotations

from enum import StrEnum
from typing import Literal
from urllib.parse import urlparse

from pydantic import Field, model_validator

from agentic_harness.governance.evaluation.contracts.immutability import (
    DeepImmutableSchema as ImmutableSchema,
)


class EvaluationResourceKind(StrEnum):
    BEDROCK_EVALUATION_JOB = "bedrock_evaluation_job"
    EVALUATOR = "evaluator"
    ONLINE_CONFIG = "online_config"
    BATCH_EVALUATION = "batch_evaluation"
    RECOMMENDATION = "recommendation"
    AB_TEST = "ab_test"
    CONFIGURATION_BUNDLE = "configuration_bundle"
    DATASET = "dataset"


class EvaluationResourceRef(ImmutableSchema):
    """Manifest-proven reference to one Evaluation-owned managed resource."""

    kind: EvaluationResourceKind
    resource_id: str = Field(min_length=1, max_length=256)
    resource_arn: str = Field(min_length=1, max_length=2048)
    ownership_name: str | None = Field(default=None, min_length=1, max_length=256)
    resource_tags: dict[str, str] = Field(default_factory=dict)
    dataset_version: str | None = Field(default=None, min_length=1, max_length=128)
    output_s3_uri: str | None = Field(default=None, pattern=r"^s3://[^/]+/.+")
    cloudwatch_log_group_name: str | None = Field(default=None, min_length=1)
    cloudwatch_log_stream_name: str | None = Field(default=None, min_length=1)
    cloudwatch_result_destination: (
        Literal[
            "DEDICATED_LOG_GROUP",
            "SOURCE_LOG_GROUP",
        ]
        | None
    ) = None

    @model_validator(mode="after")
    def _dataset_version_only_for_dataset(self) -> EvaluationResourceRef:
        if self.dataset_version and self.kind is not EvaluationResourceKind.DATASET:
            raise ValueError("dataset_version is valid only for dataset resources")
        if self.output_s3_uri and self.kind is not EvaluationResourceKind.BEDROCK_EVALUATION_JOB:
            raise ValueError("output_s3_uri is valid only for Bedrock evaluation jobs")
        if bool(self.cloudwatch_log_group_name) != bool(self.cloudwatch_log_stream_name):
            raise ValueError("CloudWatch output requires both log group and stream")
        if (
            self.cloudwatch_log_group_name
            and self.kind is not EvaluationResourceKind.BATCH_EVALUATION
        ):
            raise ValueError("CloudWatch output is valid only for AgentCore batch evaluations")
        if (
            self.cloudwatch_result_destination
            and self.kind is not EvaluationResourceKind.BATCH_EVALUATION
        ):
            raise ValueError("CloudWatch result destination is valid only for batch evaluations")
        if self.kind is EvaluationResourceKind.BEDROCK_EVALUATION_JOB and (
            len(self.resource_id) != 12 or not self.resource_id.isalnum()
        ):
            raise ValueError("Bedrock evaluation job ids must be 12 alphanumeric characters")
        return self


class EvaluationTeardownPlan(ImmutableSchema):
    """Exact owner inventory ordered from consumers to producers."""

    resources: tuple[EvaluationResourceRef, ...]
    account_id: str = Field(pattern=r"^[0-9]{12}$")
    region: str = Field(min_length=1, max_length=64)
    environment: str = Field(min_length=1, max_length=128)
    ownership_tags: dict[str, str] = Field(min_length=3)
    output_s3_uri_prefix: str | None = Field(
        default=None,
        pattern=r"^s3://[^/]+/.+",
    )

    @model_validator(mode="after")
    def _resources_are_unique(self) -> EvaluationTeardownPlan:
        keys = tuple((item.kind, item.resource_id, item.dataset_version) for item in self.resources)
        if len(keys) != len(set(keys)):
            raise ValueError("evaluation teardown resources must be unique")
        required_tag_keys = {"project", "environment", "managed-by"}
        if not required_tag_keys.issubset(self.ownership_tags):
            raise ValueError(
                "evaluation teardown ownership requires project/environment/managed-by"
            )
        if self.ownership_tags["environment"] != self.environment:
            raise ValueError("evaluation teardown environment must match its ownership tag")
        resource_prefixes = {
            EvaluationResourceKind.BEDROCK_EVALUATION_JOB: "evaluation-job/",
            EvaluationResourceKind.EVALUATOR: "evaluator/",
            EvaluationResourceKind.ONLINE_CONFIG: "online-evaluation-config/",
            EvaluationResourceKind.BATCH_EVALUATION: "batch-evaluate/",
            EvaluationResourceKind.RECOMMENDATION: "recommendation/",
            EvaluationResourceKind.AB_TEST: "ab-test/",
            EvaluationResourceKind.CONFIGURATION_BUNDLE: "configuration-bundle/",
            EvaluationResourceKind.DATASET: "dataset/",
        }
        output_root = None
        if self.output_s3_uri_prefix:
            parsed_root = urlparse(self.output_s3_uri_prefix)
            root_prefix = f"{parsed_root.path.lstrip('/').rstrip('/')}/"
            output_root = (parsed_root.netloc, root_prefix)
        for item in self.resources:
            arn_parts = item.resource_arn.split(":", 5)
            expected_service = (
                "bedrock"
                if item.kind is EvaluationResourceKind.BEDROCK_EVALUATION_JOB
                else "bedrock-agentcore"
            )
            if (
                len(arn_parts) != 6
                or arn_parts[0] != "arn"
                or not arn_parts[1]
                or arn_parts[2] != expected_service
                or arn_parts[3] != self.region
                or arn_parts[4] != self.account_id
                or not arn_parts[5].startswith(resource_prefixes[item.kind])
            ):
                raise ValueError(
                    f"{item.kind.value} ARN must belong to the plan account and region"
                )
            if not item.resource_arn.endswith(f"/{item.resource_id}"):
                raise ValueError(f"{item.kind.value} ARN must identify the exact manifest resource")
            mismatched_tags = {
                key: value
                for key, value in self.ownership_tags.items()
                if item.resource_tags.get(key) != value
            }
            if mismatched_tags:
                raise ValueError(f"{item.kind.value} resource tags do not match the teardown owner")
            if item.output_s3_uri:
                if output_root is None:
                    raise ValueError(
                        "Bedrock evaluation output requires an approved S3 output root"
                    )
                parsed_output = urlparse(item.output_s3_uri)
                output_prefix = f"{parsed_output.path.lstrip('/').rstrip('/')}/"
                if parsed_output.netloc != output_root[0] or not output_prefix.startswith(
                    output_root[1]
                ):
                    raise ValueError(
                        "Bedrock evaluation output must remain inside the approved S3 root"
                    )
        return self


__all__ = [
    "EvaluationResourceKind",
    "EvaluationResourceRef",
    "EvaluationTeardownPlan",
]
