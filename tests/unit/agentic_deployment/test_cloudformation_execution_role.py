"""CloudFormation service-role propagation and pinned botocore shape contracts."""

import boto3
import botocore
import pytest
from botocore.exceptions import ClientError
from botocore.session import Session

from agentic_harness_delivery.deployment.cloudformation import CloudFormationDeployer
from agentic_harness_testing.aws_shapes import shaped


class _Waiter:
    def wait(self, **_kwargs):
        return None


@shaped("cloudformation")
class _Client:
    def __init__(self):
        self.updated = None
        self.created_change_set = None

    def describe_stacks(self, **_kwargs):
        return {"Stacks": [{"Outputs": []}]}

    def update_stack(self, **kwargs):
        self.updated = kwargs

    def create_change_set(self, **kwargs):
        self.created_change_set = kwargs

    def execute_change_set(self, **_kwargs):
        return None

    def get_waiter(self, _name):
        return _Waiter()


@shaped("s3")
class _S3:
    def __init__(self):
        self.put = None

    def put_object(self, **kwargs):
        self.put = kwargs


@shaped("cloudformation")
class _MissingStackClient:
    def describe_stacks(self, **_kwargs):
        raise ClientError(
            {
                "Error": {
                    "Code": "ValidationError",
                    "Message": "Stack with id removed-stack does not exist",
                }
            },
            "DescribeStacks",
        )


def test_cloudformation_execution_role_is_sent_on_update() -> None:
    client = _Client()
    role_arn = "arn:aws:iam::123456789012:role/health-observability-cfn"
    deployer = CloudFormationDeployer(
        "us-west-2",
        client_factory=lambda _region: client,
        role_arn=role_arn,
    )

    deployer.deploy("health", template_body="{}")

    assert client.updated is not None
    assert client.updated["RoleARN"] == role_arn


def test_stack_outputs_can_treat_prior_stack_deletion_as_empty() -> None:
    deployer = CloudFormationDeployer(
        "us-west-2",
        client_factory=lambda _region: _MissingStackClient(),
    )

    assert deployer.stack_outputs("removed-stack", missing_ok=True) == {}


def test_stack_outputs_remains_strict_by_default() -> None:
    deployer = CloudFormationDeployer(
        "us-west-2",
        client_factory=lambda _region: _MissingStackClient(),
    )

    with pytest.raises(ClientError):
        deployer.stack_outputs("removed-stack")


def test_cloudformation_execution_role_is_sent_on_create_change_set() -> None:
    client = _Client()
    role_arn = "arn:aws:iam::123456789012:role/health-observability-cfn"
    deployer = CloudFormationDeployer(
        "us-west-2",
        client_factory=lambda _region: client,
        role_arn=role_arn,
    )

    deployer._create_via_change_set(
        "health",
        {
            "TemplateBody": "{}",
            "Parameters": [],
            "Capabilities": ["CAPABILITY_NAMED_IAM"],
            "Tags": [],
            "RoleARN": role_arn,
        },
    )

    assert client.created_change_set is not None
    assert client.created_change_set["RoleARN"] == role_arn


def test_oversized_template_is_staged_as_encrypted_content_addressed_artifact() -> None:
    client = _Client()
    s3 = _S3()
    key_arn = "arn:aws:kms:us-west-2:123456789012:key/template"
    deployer = CloudFormationDeployer(
        "us-west-2",
        client_factory=lambda _region: client,
        template_artifact_bucket="deployment-artifacts",
        template_artifact_kms_key_arn=key_arn,
        s3_client_factory=lambda _region: s3,
    )

    deployer.deploy("large-template", template_body="x" * 51_201)

    assert client.updated is not None
    assert "TemplateBody" not in client.updated
    assert client.updated["TemplateURL"].startswith(
        "https://deployment-artifacts.s3.us-west-2.amazonaws.com/cloudformation/templates/"
    )
    assert s3.put is not None
    assert s3.put["Bucket"] == "deployment-artifacts"
    assert s3.put["Body"] == b"x" * 51_201
    assert s3.put["ServerSideEncryption"] == "aws:kms"
    assert s3.put["SSEKMSKeyId"] == key_arn


def test_oversized_template_without_artifact_bucket_fails_before_aws() -> None:
    client = _Client()
    deployer = CloudFormationDeployer(
        "us-west-2",
        client_factory=lambda _region: client,
    )

    with pytest.raises(ValueError, match="template_artifact_bucket"):
        deployer.deploy("large-template", template_body="x" * 51_201)

    assert client.updated is None


def test_pinned_botocore_cloudformation_shapes_accept_role_arn() -> None:
    assert boto3.__version__ == "1.44.3"
    assert botocore.__version__ == "1.44.3"
    service = Session().get_service_model("cloudformation")

    assert "RoleARN" in service.operation_model("UpdateStack").input_shape.members
    assert "RoleARN" in service.operation_model("CreateChangeSet").input_shape.members
