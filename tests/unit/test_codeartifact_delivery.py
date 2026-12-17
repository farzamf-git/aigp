"""Offline security and lifecycle tests for AIGP CodeArtifact delivery."""

from __future__ import annotations

import io
import os
import shutil
import tarfile
import tomllib
from dataclasses import replace
from pathlib import Path
from types import SimpleNamespace
from zipfile import ZIP_DEFLATED, ZipFile

import pytest
import yaml

from agentic_harness_delivery.cd.codeartifact import (
    PackageCandidate,
    PackageCandidateManifest,
    PackagePublicationPolicy,
    PackageRepositoryBinding,
    create_candidate_manifest,
    promote_candidate,
    publish_candidate,
    verify_release_candidate,
)
from agentic_harness_delivery.cd.integrations.aws.kms_signing import (
    AwsKmsManifestSigner,
    AwsKmsManifestVerifier,
)
from agentic_harness_delivery.deployment.codeartifact import (
    CodeArtifactDeploymentBinding,
    CodeArtifactStackParameters,
    deploy_codeartifact_stack,
)
from agentic_harness_testing.aws_shapes import shaped
from agentic_harness_testing.publication.provenance import RepositoryProvenance
from agentic_harness_testing.publication.source_fingerprints import (
    DistributionSourceFingerprint,
)
from agentic_harness_testing.publication.supply_chain import (
    artifact_record,
    generate_publication_bundle,
)

ROOT = Path(__file__).parents[2]
ACCOUNT = "123456789012"
REGION = "us-west-2"
SIGNING_KEY_ARN = f"arn:aws:kms:{REGION}:{ACCOUNT}:key/00000000-0000-0000-0000-000000000002"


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
    return yaml.load(
        (ROOT / "infra/cloudformation/delivery/codeartifact.yaml").read_text(encoding="utf-8"),
        Loader=_Loader,
    )


def _stack_outputs() -> dict[str, str]:
    return {
        "AccountId": ACCOUNT,
        "Region": REGION,
        "DomainName": "aigp-agentic-harness",
        "DomainArn": (f"arn:aws:codeartifact:{REGION}:{ACCOUNT}:domain/aigp-agentic-harness"),
        "DomainOwner": ACCOUNT,
        "StagingRepositoryName": "harness-staging",
        "StagingRepositoryArn": (
            f"arn:aws:codeartifact:{REGION}:{ACCOUNT}:repository/"
            "aigp-agentic-harness/harness-staging"
        ),
        "ReleaseRepositoryName": "harness-release",
        "ReleaseRepositoryArn": (
            f"arn:aws:codeartifact:{REGION}:{ACCOUNT}:repository/"
            "aigp-agentic-harness/harness-release"
        ),
        "PackageGroupArn": (
            f"arn:aws:codeartifact:{REGION}:{ACCOUNT}:package-group/"
            "aigp-agentic-harness/pypi//aigp~"
        ),
        "ReleaseSigningKeyArn": SIGNING_KEY_ARN,
        "PublisherRoleArn": f"arn:aws:iam::{ACCOUNT}:role/harness-publisher",
        "PromoterRoleArn": f"arn:aws:iam::{ACCOUNT}:role/harness-promoter",
        "ReaderRoleArn": f"arn:aws:iam::{ACCOUNT}:role/harness-reader",
        "GitHubOidcProviderArn": (
            f"arn:aws:iam::{ACCOUNT}:oidc-provider/token.actions.githubusercontent.com"
        ),
        "GitHubActionsReaderRoleArn": (f"arn:aws:iam::{ACCOUNT}:role/harness-github-reader"),
        "ConsumerCodeBuildReaderRoleArn": (f"arn:aws:iam::{ACCOUNT}:role/harness-codebuild-reader"),
        "AuditLogGroupName": "/aigp/agentic-harness/codeartifact/prod",
        "AuditLogGroupArn": (
            f"arn:aws:logs:{REGION}:{ACCOUNT}:log-group:/aigp/agentic-harness/codeartifact/prod:*"
        ),
    }


def _binding() -> PackageRepositoryBinding:
    output = _stack_outputs()
    return PackageRepositoryBinding(
        schema_version="3",
        stack_name="aigp-agentic-harness-packages",
        generated_at="2026-09-29T00:00:00+00:00",
        account_id=output["AccountId"],
        region=output["Region"],
        domain_name=output["DomainName"],
        domain_arn=output["DomainArn"],
        domain_owner=output["DomainOwner"],
        staging_repository_name=output["StagingRepositoryName"],
        staging_repository_arn=output["StagingRepositoryArn"],
        release_repository_name=output["ReleaseRepositoryName"],
        release_repository_arn=output["ReleaseRepositoryArn"],
        package_group_arn=output["PackageGroupArn"],
        release_signing_key_arn=output["ReleaseSigningKeyArn"],
        publisher_role_arn=output["PublisherRoleArn"],
        promoter_role_arn=output["PromoterRoleArn"],
        reader_role_arn=output["ReaderRoleArn"],
        github_oidc_provider_arn=output["GitHubOidcProviderArn"],
        github_actions_reader_role_arn=output["GitHubActionsReaderRoleArn"],
        consumer_codebuild_reader_role_arn=output["ConsumerCodeBuildReaderRoleArn"],
        audit_log_group_name=output["AuditLogGroupName"],
        audit_log_group_arn=output["AuditLogGroupArn"],
    )


def _parameters() -> CodeArtifactStackParameters:
    key = f"arn:aws:kms:{REGION}:{ACCOUNT}:key/00000000-0000-0000-0000-000000000001"
    return CodeArtifactStackParameters(
        package_kms_key_arn=key,
        audit_log_kms_key_arn=key,
        publisher_principal_arn=f"arn:aws:iam::{ACCOUNT}:role/package-builder",
        promoter_principal_arn=f"arn:aws:iam::{ACCOUNT}:role/release-manager",
        reader_principal_arn=f"arn:aws:iam::{ACCOUNT}:role/workload-builder",
        consumer_name="example-agent",
        github_repository="example-org/example-agent",
        github_subject_prefix="repo:example-org/example-agent",
        consumer_codebuild_principal_arns=(
            f"arn:aws:iam::{ACCOUNT}:role/consumer-ci",
            f"arn:aws:iam::{ACCOUNT}:role/consumer-cd",
        ),
    )


def _actions(role: dict) -> set[str]:
    actions: set[str] = set()
    properties = role["Properties"]
    policy_documents = [policy["PolicyDocument"] for policy in properties.get("Policies", ())]
    if "PolicyDocument" in properties:
        policy_documents.append(properties["PolicyDocument"])
    for policy_document in policy_documents:
        for statement in policy_document["Statement"]:
            value = statement["Action"]
            actions.update((value,) if isinstance(value, str) else value)
    return actions


def test_template_is_private_retained_and_uses_package_origin_controls() -> None:
    resources = _template()["Resources"]
    domain = resources["PackageDomain"]
    public = resources["PublicRepository"]
    staging = resources["StagingRepository"]
    release = resources["ReleaseRepository"]
    package_group = resources["HarnessPackageGroup"]

    for resource in (domain, public, staging, release, package_group):
        assert resource["DeletionPolicy"] == "RetainExceptOnCreate"
        assert resource["UpdateReplacePolicy"] == "Retain"
    assert domain["Properties"]["EncryptionKey"] == [
        "CreatePackageKmsKey",
        "PackageEncryptionKey.Arn",
        "PackageKmsKeyArn",
    ]
    assert public["Properties"]["ExternalConnections"] == ["public:pypi"]
    assert "Upstreams" not in public["Properties"]
    assert "ExternalConnections" not in staging["Properties"]
    assert staging["Properties"]["Upstreams"] == ["PublicRepository.Name"]
    assert "ExternalConnections" not in release["Properties"]
    assert release["Properties"]["Upstreams"] == ["PublicRepository.Name"]
    assert package_group["Properties"]["Pattern"] == "/pypi//aigp~"
    restrictions = package_group["Properties"]["OriginConfiguration"]["Restrictions"]
    assert restrictions["ExternalUpstream"]["RestrictionMode"] == "BLOCK"
    assert restrictions["InternalUpstream"]["RestrictionMode"] == "BLOCK"
    assert restrictions["Publish"]["RestrictionMode"] == "ALLOW_SPECIFIC_REPOSITORIES"
    assert restrictions["Publish"]["Repositories"] == ["StagingRepository.Name"]


def test_template_self_provisions_retained_rotating_keys_by_default() -> None:
    template = _template()
    resources = template["Resources"]

    assert template["Parameters"]["PackageKmsKeyArn"]["Default"] == ""
    assert template["Parameters"]["AuditLogKmsKeyArn"]["Default"] == ""
    assert template["Conditions"]["CreatePackageKmsKey"] == ["PackageKmsKeyArn", ""]
    assert template["Conditions"]["CreateAuditKmsKey"] == ["AuditLogKmsKeyArn", ""]

    package_key = resources["PackageEncryptionKey"]
    audit_key = resources["AuditEncryptionKey"]
    for key in (package_key, audit_key):
        assert key["DeletionPolicy"] == "RetainExceptOnCreate"
        assert key["UpdateReplacePolicy"] == "Retain"
        assert key["Properties"]["EnableKeyRotation"] is True
        assert key["Properties"]["PendingWindowInDays"] == "KmsDeletionWindowDays"

    package_policy = package_key["Properties"]["KeyPolicy"]
    assert "kms:ViaService" in str(package_policy)
    assert "codeartifact.${AWS::Region}.${AWS::URLSuffix}" in str(package_policy)
    assert "kms:GrantIsForAWSResource" in str(package_policy)

    audit_policy = audit_key["Properties"]["KeyPolicy"]
    assert "logs.${AWS::Region}.${AWS::URLSuffix}" in str(audit_policy)
    assert "kms:EncryptionContext:aws:logs:arn" in str(audit_policy)
    assert "cloudtrail.amazonaws.com" in str(audit_policy)
    assert "kms:EncryptionContext:aws:cloudtrail:arn" in str(audit_policy)

    for alias_name in ("PackageEncryptionKeyAlias", "AuditEncryptionKeyAlias"):
        alias = resources[alias_name]
        assert alias["DeletionPolicy"] == "RetainExceptOnCreate"
        assert alias["UpdateReplacePolicy"] == "Retain"

    signing_key = resources["ReleaseSigningKey"]
    assert signing_key["DeletionPolicy"] == "RetainExceptOnCreate"
    assert signing_key["UpdateReplacePolicy"] == "Retain"
    assert signing_key["Properties"]["KeySpec"] == "ECC_NIST_P256"
    assert signing_key["Properties"]["KeyUsage"] == "SIGN_VERIFY"
    assert signing_key["Properties"]["MultiRegion"] is False
    assert "EnableKeyRotation" not in signing_key["Properties"]
    signing_alias = resources["ReleaseSigningKeyAlias"]
    assert signing_alias["DeletionPolicy"] == "RetainExceptOnCreate"
    assert signing_alias["Properties"]["TargetKeyId"] == "ReleaseSigningKey"


def test_template_separates_publish_promote_and_read_permissions() -> None:
    resources = _template()["Resources"]
    publisher = _actions(resources["PublisherRole"])
    promoter = _actions(resources["PromoterRole"])
    reader = _actions(resources["ReleaseReaderManagedPolicy"])

    assert "codeartifact:PublishPackageVersion" in publisher
    assert "codeartifact:CopyPackageVersions" not in publisher
    assert "codeartifact:ReadFromRepository" not in publisher
    assert {"kms:Sign", "kms:Verify", "kms:GetPublicKey"}.issubset(publisher)
    assert "codeartifact:CopyPackageVersions" in promoter
    assert "codeartifact:PublishPackageVersion" not in promoter
    assert "codeartifact:GetAuthorizationToken" not in promoter
    assert {"kms:Verify", "kms:GetPublicKey"}.issubset(promoter)
    assert "kms:Sign" not in promoter
    assert "codeartifact:ReadFromRepository" in reader
    assert "codeartifact:PublishPackageVersion" not in reader
    assert "codeartifact:CopyPackageVersions" not in reader
    assert {"kms:Verify", "kms:GetPublicKey"}.issubset(reader)
    assert "kms:Sign" not in reader
    for role_name in (
        "ReaderRole",
        "GitHubActionsReaderRole",
        "ConsumerCodeBuildReaderRole",
    ):
        assert resources[role_name]["Properties"]["ManagedPolicyArns"] == [
            "ReleaseReaderManagedPolicy"
        ]
        assert "Policies" not in resources[role_name]["Properties"]

    for repository in ("StagingRepository", "ReleaseRepository"):
        statements = resources[repository]["Properties"]["PermissionsPolicyDocument"]["Statement"]
        assert [statement["Sid"] for statement in statements] == ["DenyInsecureTransport"]

    promoter_policy = resources["PromoterRole"]["Properties"]["Policies"][0]["PolicyDocument"][
        "Statement"
    ]
    copy = next(item for item in promoter_policy if item["Sid"] == "CopyExactVersionsToRelease")
    assert "ReleaseRepository.Arn" in copy["Resource"]
    assert "*" not in copy["Resource"]
    policy_documents = [
        resources["PublisherRole"]["Properties"]["Policies"][0]["PolicyDocument"],
        resources["PromoterRole"]["Properties"]["Policies"][0]["PolicyDocument"],
        resources["ReleaseReaderManagedPolicy"]["Properties"]["PolicyDocument"],
    ]
    package_resources = [
        resource
        for policy_document in policy_documents
        for statement in policy_document["Statement"]
        for resource in (
            statement.get("Resource", ())
            if isinstance(statement.get("Resource"), list)
            else (statement.get("Resource"),)
        )
        if isinstance(resource, str) and "/pypi//aigp-agentic-harness" in resource
    ]
    assert package_resources
    assert all(":package/${DomainName}/" in resource for resource in package_resources)
    assert all(":repository/" not in resource for resource in package_resources)
    for resource_name, sid in (
        ("PublisherRole", "SignReleaseCandidateManifest"),
        ("PromoterRole", "VerifyReleaseCandidateManifest"),
        ("ReleaseReaderManagedPolicy", "VerifyPromotedReleaseManifest"),
    ):
        properties = resources[resource_name]["Properties"]
        statements = (
            properties["Policies"][0]["PolicyDocument"]["Statement"]
            if "Policies" in properties
            else properties["PolicyDocument"]["Statement"]
        )
        signing = next(item for item in statements if item["Sid"] == sid)
        assert signing["Resource"] == "ReleaseSigningKey.Arn"
        assert signing["Condition"]["StringEquals"]["kms:SigningAlgorithm"] == "ECDSA_SHA_256"


def test_operation_roles_require_exact_attributed_sessions() -> None:
    resources = _template()["Resources"]
    expected = {
        "PublisherRole": ("PublisherPrincipalArn", "publish", "harness-package-publisher"),
        "PromoterRole": ("PromoterPrincipalArn", "promote", "harness-package-promoter"),
        "ReaderRole": ("ReaderPrincipalArn", "read", "harness-package-reader"),
    }
    for role_name, (principal, operation, source_identity) in expected.items():
        statements = resources[role_name]["Properties"]["AssumeRolePolicyDocument"]["Statement"]
        assert all(statement["Principal"]["AWS"] == principal for statement in statements)

        assume = next(
            statement
            for statement in statements
            if statement["Effect"] == "Allow"
            and statement["Action"] == ["sts:AssumeRole", "sts:SetSourceIdentity"]
        )
        assume_condition = assume["Condition"]
        assert assume_condition["StringEquals"]["sts:SourceIdentity"] == source_identity
        assert "aws:RequestTag/harness-operation" not in assume_condition["StringEquals"]

        missing_tag_deny = next(
            statement
            for statement in statements
            if statement["Effect"] == "Deny" and statement["Action"] == "sts:AssumeRole"
        )
        assert missing_tag_deny["Condition"]["Null"]["aws:RequestTag/harness-operation"] == "true"

        tag = next(statement for statement in statements if statement["Action"] == "sts:TagSession")
        tag_condition = tag["Condition"]
        assert tag_condition["StringEquals"]["aws:RequestTag/harness-operation"] == operation
        assert "sts:SourceIdentity" not in tag_condition["StringEquals"]
        assert tag_condition["ForAllValues:StringEquals"]["aws:TagKeys"] == ["harness-operation"]


def test_github_reader_uses_exact_oidc_audience_repository_and_refs() -> None:
    template = _template()
    parameters = template["Parameters"]
    resources = template["Resources"]

    assert "GitHubRepository" not in parameters
    assert "Default" not in parameters["ConsumerName"]
    assert "Default" not in parameters["GitHubSubjectPrefix"]
    assert parameters["GitHubMainBranch"]["Default"] == "main"
    provider = resources["GitHubActionsOidcProvider"]
    assert provider["Condition"] == "CreateGitHubOidcProvider"
    assert provider["DeletionPolicy"] == "RetainExceptOnCreate"
    assert provider["UpdateReplacePolicy"] == "Retain"
    assert provider["Properties"]["Url"] == "https://token.actions.githubusercontent.com"
    assert provider["Properties"]["ClientIdList"] == ["sts.amazonaws.com"]
    assert "ThumbprintList" not in provider["Properties"]

    role = resources["GitHubActionsReaderRole"]
    statements = role["Properties"]["AssumeRolePolicyDocument"]["Statement"]
    assert len(statements) == 1
    trust = statements[0]
    assert trust["Action"] == "sts:AssumeRoleWithWebIdentity"
    assert trust["Principal"]["Federated"] == [
        "CreateGitHubOidcProvider",
        "GitHubActionsOidcProvider",
        "GitHubOidcProviderArn",
    ]
    conditions = trust["Condition"]["StringEquals"]
    assert conditions["token.actions.githubusercontent.com:aud"] == "sts.amazonaws.com"
    assert conditions["token.actions.githubusercontent.com:sub"] == [
        "${GitHubSubjectPrefix}:ref:refs/heads/${GitHubMainBranch}",
        "${GitHubSubjectPrefix}:pull_request",
    ]
    assert "StringLike" not in trust["Condition"]


def test_codebuild_reader_requires_exact_principals_source_identity_and_tags() -> None:
    resources = _template()["Resources"]
    role = resources["ConsumerCodeBuildReaderRole"]

    assert role["Condition"] == "HasConsumerCodeBuildPrincipals"
    statements = role["Properties"]["AssumeRolePolicyDocument"]["Statement"]
    assert all(
        statement["Principal"]["AWS"] == "arn:${AWS::Partition}:iam::${AWS::AccountId}:root"
        for statement in statements
    )
    assume = next(
        statement
        for statement in statements
        if statement["Sid"] == "ExactAttributedConsumerCodeBuildReaders"
    )
    assert assume["Action"] == ["sts:AssumeRole", "sts:SetSourceIdentity"]
    assert assume["Condition"]["ArnEquals"]["aws:PrincipalArn"] == (
        "ConsumerCodeBuildPrincipalArns"
    )
    assert assume["Condition"]["StringEquals"]["sts:SourceIdentity"] == (
        "${ConsumerName}-codebuild-package-reader"
    )
    assert {
        statement["Condition"]["Null"].get("aws:RequestTag/harness-operation")
        for statement in statements
        if statement["Effect"] == "Deny"
    } == {None, "true"}
    assert {
        statement["Condition"]["Null"].get("aws:RequestTag/harness-consumer")
        for statement in statements
        if statement["Effect"] == "Deny"
    } == {None, "true"}
    tags = next(
        statement
        for statement in statements
        if statement["Sid"] == "AllowExactConsumerCodeBuildSessionTags"
    )
    assert tags["Action"] == "sts:TagSession"
    assert tags["Condition"]["StringEquals"]["aws:RequestTag/harness-operation"] == "read"
    assert tags["Condition"]["StringEquals"]["aws:RequestTag/harness-consumer"] == "ConsumerName"
    assert tags["Condition"]["ForAllValues:StringEquals"]["aws:TagKeys"] == [
        "harness-operation",
        "harness-consumer",
    ]
    assert tags["Condition"]["Null"]["aws:TagKeys"] == "false"


def test_audit_events_use_kms_encrypted_retained_cloudwatch_logs() -> None:
    resources = _template()["Resources"]
    archive = resources["PackageAuditArchive"]
    trail = resources["PackageAuditTrail"]
    log_group = resources["PackageAuditLogGroup"]
    rule = resources["PackageAuditRule"]

    assert archive["DeletionPolicy"] == "RetainExceptOnCreate"
    assert archive["UpdateReplacePolicy"] == "Retain"
    assert archive["Properties"]["VersioningConfiguration"]["Status"] == "Enabled"
    assert archive["Properties"]["PublicAccessBlockConfiguration"] == {
        "BlockPublicAcls": True,
        "BlockPublicPolicy": True,
        "IgnorePublicAcls": True,
        "RestrictPublicBuckets": True,
    }
    assert archive["Properties"]["BucketEncryption"]["ServerSideEncryptionConfiguration"][0][
        "ServerSideEncryptionByDefault"
    ]["KMSMasterKeyID"] == [
        "CreateAuditKmsKey",
        "AuditEncryptionKey.Arn",
        "AuditLogKmsKeyArn",
    ]

    assert trail["Properties"]["IsLogging"] is True
    assert trail["Properties"]["IsMultiRegionTrail"] is False
    assert trail["Properties"]["EnableLogFileValidation"] is True
    assert trail["Properties"]["EventSelectors"] == [
        {"IncludeManagementEvents": True, "ReadWriteType": "All"}
    ]
    assert trail["Properties"]["KMSKeyId"] == [
        "CreateAuditKmsKey",
        "AuditEncryptionKey.Arn",
        "AuditLogKmsKeyArn",
    ]
    archive_policy = resources["PackageAuditArchivePolicy"]["Properties"]["PolicyDocument"]
    assert "cloudtrail.amazonaws.com" in str(archive_policy)
    assert "aws:SourceArn" in str(archive_policy)
    assert "s3:x-amz-acl" in str(archive_policy)

    assert log_group["DeletionPolicy"] == "RetainExceptOnCreate"
    assert log_group["Properties"]["KmsKeyId"] == [
        "CreateAuditKmsKey",
        "AuditEncryptionKey.Arn",
        "AuditLogKmsKeyArn",
    ]
    assert log_group["Properties"]["RetentionInDays"] == "AuditLogRetentionDays"
    assert rule["Properties"]["EventPattern"]["detail"]["eventSource"] == [
        "codeartifact.amazonaws.com"
    ]
    assert rule["Properties"]["Targets"][0]["Arn"] == "PackageAuditLogGroup.Arn"
    assert rule["Properties"]["Targets"][0]["RetryPolicy"] == {
        "MaximumEventAgeInSeconds": 86400,
        "MaximumRetryAttempts": 185,
    }
    policy = resources["PackageAuditLogDeliveryPolicy"]["Properties"]["PolicyDocument"]
    assert "events.amazonaws.com" in str(policy)
    assert "aws:SourceArn" in str(policy)


def test_template_exports_complete_non_secret_infrastructure_binding() -> None:
    outputs = _template()["Outputs"]

    assert {
        "DomainArn",
        "PublicRepositoryArn",
        "StagingRepositoryArn",
        "ReleaseRepositoryArn",
        "PackageGroupArn",
        "PackageEncryptionKeyArn",
        "AuditEncryptionKeyArn",
        "ReleaseSigningKeyArn",
        "PublisherRoleArn",
        "PromoterRoleArn",
        "ReaderRoleArn",
        "GitHubOidcProviderArn",
        "GitHubActionsReaderRoleArn",
        "ConsumerCodeBuildReaderRoleArn",
        "AuditLogGroupArn",
        "AuditTrailArn",
        "AuditArchiveBucketArn",
    }.issubset(outputs)


def test_stack_parameters_and_generated_binding_fail_closed(tmp_path: Path) -> None:
    parameters = _parameters()
    rendered = parameters.to_cloudformation_parameters(region=REGION)

    assert rendered["EnvironmentName"] == "prod"
    assert rendered["StagingRepositoryName"] != rendered["ReleaseRepositoryName"]
    assert rendered["GitHubSubjectPrefix"] == "repo:example-org/example-agent"
    assert rendered["GitHubMainBranch"] == "main"
    assert rendered["ConsumerName"] == "example-agent"
    assert rendered["ConsumerCodeBuildPrincipalArns"] == (
        f"arn:aws:iam::{ACCOUNT}:role/consumer-ci,arn:aws:iam::{ACCOUNT}:role/consumer-cd"
    )
    with pytest.raises(ValueError, match="deployment Region"):
        replace(
            parameters,
            package_kms_key_arn=(
                f"arn:aws:kms:us-east-1:{ACCOUNT}:key/00000000-0000-0000-0000-000000000001"
            ),
        ).validate(region=REGION)
    with pytest.raises(RuntimeError, match="deploy first"):
        CodeArtifactDeploymentBinding.load(tmp_path / "missing.json")
    missing_signing_key = _stack_outputs()
    missing_signing_key.pop("ReleaseSigningKeyArn")
    with pytest.raises(RuntimeError, match="ReleaseSigningKeyArn"):
        CodeArtifactDeploymentBinding.from_stack_outputs(
            stack_name="aigp-agentic-harness-packages",
            outputs=missing_signing_key,
        )

    binding = CodeArtifactDeploymentBinding.from_stack_outputs(
        stack_name="aigp-agentic-harness-packages",
        outputs=_stack_outputs(),
    )
    path = binding.write(tmp_path / "outputs.json")
    assert CodeArtifactDeploymentBinding.load(path) == binding
    assert binding.release_signing_key_arn == SIGNING_KEY_ARN
    github_only_outputs = _stack_outputs()
    github_only_outputs["ConsumerCodeBuildReaderRoleArn"] = ""
    github_only_binding = CodeArtifactDeploymentBinding.from_stack_outputs(
        stack_name="aigp-agentic-harness-packages",
        outputs=github_only_outputs,
    )
    assert github_only_binding.consumer_codebuild_reader_role_arn == ""

    bootstrap = CodeArtifactStackParameters(
        publisher_principal_arn=f"arn:aws:iam::{ACCOUNT}:role/package-builder",
        promoter_principal_arn=f"arn:aws:iam::{ACCOUNT}:role/release-manager",
        reader_principal_arn=f"arn:aws:iam::{ACCOUNT}:role/workload-builder",
        consumer_name="example-agent",
        github_repository="example-org/example-agent",
        github_subject_prefix="repo:example-org/example-agent",
    )
    bootstrap_parameters = bootstrap.to_cloudformation_parameters(region=REGION)
    assert bootstrap_parameters["PackageKmsKeyArn"] == ""
    assert bootstrap_parameters["AuditLogKmsKeyArn"] == ""
    with pytest.raises(RuntimeError, match="release signing key"):
        replace(
            _binding(),
            release_signing_key_arn=(
                f"arn:aws:kms:us-east-1:{ACCOUNT}:key/00000000-0000-0000-0000-000000000002"
            ),
        ).validate()
    with pytest.raises(ValueError, match="consumer CodeBuild reader"):
        replace(
            parameters,
            consumer_codebuild_principal_arns=("arn:aws:iam::999999999999:role/foreign",),
        ).validate(region=REGION)
    with pytest.raises(ValueError, match="GitHub repository"):
        replace(parameters, github_repository="example-org/*").validate(region=REGION)
    immutable = replace(
        parameters,
        github_subject_prefix=(
            "repo:example-org@337892931/example-agent@1394073187"
        ),
    )
    assert (
        immutable.to_cloudformation_parameters(region=REGION)["GitHubSubjectPrefix"]
        == "repo:example-org@337892931/example-agent@1394073187"
    )
    with pytest.raises(ValueError, match="configured repository"):
        replace(
            parameters,
            github_subject_prefix="repo:other-owner@1/example-agent@1394073187",
        ).validate(region=REGION)


def test_publication_contract_requires_release_signing_key_output() -> None:
    publication = tomllib.loads(
        (ROOT / "blueprints/release/codeartifact-publication.toml").read_text(encoding="utf-8")
    )
    assert "ReleaseSigningKeyArn" in publication["required_stack_outputs"]
    assert "GitHubActionsReaderRoleArn" in publication["required_stack_outputs"]
    assert "ConsumerCodeBuildReaderRoleArn" in publication["required_stack_outputs"]


def test_deployment_uses_reusable_cloudformation_boundary(tmp_path: Path) -> None:
    class Deployer:
        kwargs = None

        def deploy(self, stack_name, **kwargs):
            self.kwargs = kwargs
            return SimpleNamespace(
                stack_name=stack_name,
                outputs=_stack_outputs(),
            )

    deployer = Deployer()
    result, binding = deploy_codeartifact_stack(
        REGION,
        _parameters(),
        outputs_path=tmp_path / "outputs.json",
        deployer=deployer,
    )

    assert result.stack_name == "aigp-agentic-harness-packages"
    assert deployer.kwargs["template_path"].endswith(
        "infra/cloudformation/delivery/codeartifact.yaml"
    )
    assert deployer.kwargs["capabilities"] == ("CAPABILITY_NAMED_IAM",)
    assert binding.domain_owner == ACCOUNT


def _write_distribution(
    directory: Path,
    *,
    name: str,
    normalized_name: str,
    version: str,
) -> None:
    metadata = f"Metadata-Version: 2.4\nName: {name}\nVersion: {version}\n\n".encode()
    wheel = directory / f"{normalized_name}-{version}-py3-none-any.whl"
    with ZipFile(wheel, "w", ZIP_DEFLATED) as archive:
        archive.writestr(f"{normalized_name}-{version}.dist-info/METADATA", metadata)
    sdist = directory / f"{name}-{version}.tar.gz"
    with tarfile.open(sdist, "w:gz") as archive:
        info = tarfile.TarInfo(f"{name}-{version}/PKG-INFO")
        info.size = len(metadata)
        archive.addfile(info, io.BytesIO(metadata))


@shaped("kms")
class _Kms:
    def get_public_key(self, **kwargs):
        assert kwargs == {"KeyId": SIGNING_KEY_ARN}
        return {
            "KeyId": SIGNING_KEY_ARN,
            "KeyUsage": "SIGN_VERIFY",
            "SigningAlgorithms": ["ECDSA_SHA_256", "RSASSA_PSS_SHA_256"],
        }

    def sign(self, **kwargs):
        assert kwargs["KeyId"] == SIGNING_KEY_ARN
        assert kwargs["MessageType"] == "DIGEST"
        return {
            "KeyId": SIGNING_KEY_ARN,
            "SigningAlgorithm": kwargs["SigningAlgorithm"],
            "Signature": b"kms:" + kwargs["Message"],
        }

    def verify(self, **kwargs):
        return {
            "KeyId": SIGNING_KEY_ARN,
            "SigningAlgorithm": kwargs["SigningAlgorithm"],
            "SignatureValid": kwargs["Signature"] == b"kms:" + kwargs["Message"],
        }


def _signed_candidate(
    tmp_path: Path,
    *,
    package_names: tuple[str, ...] = ("aigp-agentic-harness",),
) -> tuple[PackageCandidateManifest, Path, AwsKmsManifestVerifier]:
    for package_name in package_names:
        _write_distribution(
            tmp_path,
            name=package_name,
            normalized_name=package_name.replace("-", "_"),
            version="0.1.0",
        )
    artifacts = tuple(
        artifact_record(
            next(tmp_path.glob(f"{package_name.replace('-', '_')}-0.1.0-*.whl")),
            distribution=package_name,
            kind="wheel",
        )
        for package_name in package_names
    ) + tuple(
        artifact_record(
            tmp_path / f"{package_name}-0.1.0.tar.gz",
            distribution=package_name,
            kind="sdist",
        )
        for package_name in package_names
    )
    kms = _Kms()
    publication = tmp_path / "publication"
    generate_publication_bundle(
        publication,
        release_version="0.1.0",
        artifacts=artifacts,
        public_api_sha256="a" * 64,
        version_source_sha256="b" * 64,
        source_provenance=RepositoryProvenance(
            repository="agentic-harness",
            revision="d" * 40,
        ),
        source_fingerprints=tuple(
            DistributionSourceFingerprint(
                distribution=package_name,
                sha256="c" * 64,
            )
            for package_name in sorted(package_names)
        ),
        signer=AwsKmsManifestSigner(
            key_arn=SIGNING_KEY_ARN,
            region_name=REGION,
            client=kms,
        ),
    )
    verifier = AwsKmsManifestVerifier(
        trusted_key_arn=SIGNING_KEY_ARN,
        region_name=REGION,
        allowed_algorithms=("ECDSA_SHA_256",),
        client=kms,
    )
    candidate = create_candidate_manifest(
        tmp_path,
        packages=package_names,
        release_version="0.1.0",
        publication_directory=publication,
        verifier=verifier,
        trusted_key_id=SIGNING_KEY_ARN,
        allowed_signing_algorithms=("ECDSA_SHA_256",),
    )
    return candidate, publication, verifier


def test_candidate_manifest_binds_wheel_and_sdist_hashes(tmp_path: Path) -> None:
    candidate, _, _ = _signed_candidate(tmp_path)

    assert candidate.release_version == "0.1.0"
    assert len(candidate.packages[0].assets) == 2
    assert all(len(asset.sha256) == 64 for asset in candidate.packages[0].assets)
    assert candidate.supply_chain.signing_key_arn == SIGNING_KEY_ARN
    assert candidate.supply_chain.signing_algorithm == "ECDSA_SHA_256"
    path = candidate.write(tmp_path / "candidate.json")
    assert PackageCandidateManifest.load(path) == candidate


def test_candidate_manifest_binds_all_three_harness_distributions(tmp_path: Path) -> None:
    packages = (
        "aigp-agentic-harness",
        "aigp-agentic-harness-delivery",
        "aigp-agentic-harness-testing",
    )
    candidate, _, _ = _signed_candidate(tmp_path, package_names=packages)

    assert tuple(package.name for package in candidate.packages) == packages
    assert sum(len(package.assets) for package in candidate.packages) == 6


def test_candidate_creation_rejects_asset_changed_after_signing(tmp_path: Path) -> None:
    candidate, publication, verifier = _signed_candidate(tmp_path)
    wheel = next(
        tmp_path / asset.filename
        for asset in candidate.packages[0].assets
        if asset.filename.endswith(".whl")
    )
    wheel.write_bytes(wheel.read_bytes() + b"tampered")

    with pytest.raises(RuntimeError, match="changed after certification"):
        create_candidate_manifest(
            tmp_path,
            packages=(candidate.packages[0].name,),
            release_version=candidate.release_version,
            publication_directory=publication,
            verifier=verifier,
            trusted_key_id=SIGNING_KEY_ARN,
            allowed_signing_algorithms=("ECDSA_SHA_256",),
        )


def test_candidate_creation_ignores_unsigned_stale_artifacts(tmp_path: Path) -> None:
    candidate, publication, verifier = _signed_candidate(tmp_path)
    stale = tmp_path / "aigp_agentic_harness-0.0.9-py3-none-any.whl"
    stale.write_bytes(b"not part of the signed manifest")

    recreated = create_candidate_manifest(
        tmp_path,
        packages=(candidate.packages[0].name,),
        release_version=candidate.release_version,
        publication_directory=publication,
        verifier=verifier,
        trusted_key_id=SIGNING_KEY_ARN,
        allowed_signing_algorithms=("ECDSA_SHA_256",),
    )

    assert recreated.packages == candidate.packages


def test_candidate_creation_rejects_wrong_trusted_signing_key(tmp_path: Path) -> None:
    candidate, publication, verifier = _signed_candidate(tmp_path)

    with pytest.raises(RuntimeError, match="trusted signing policy"):
        create_candidate_manifest(
            tmp_path,
            packages=(candidate.packages[0].name,),
            release_version=candidate.release_version,
            publication_directory=publication,
            verifier=verifier,
            trusted_key_id=SIGNING_KEY_ARN[:-1] + "3",
            allowed_signing_algorithms=("ECDSA_SHA_256",),
        )


def test_publication_policy_reflects_matching_reviewed_switches() -> None:
    policy = PackagePublicationPolicy.load(ROOT)
    publication = tomllib.loads(
        (ROOT / "blueprints/release/codeartifact-publication.toml").read_text(encoding="utf-8")
    )

    assert policy.publication_enabled is publication["publication_enabled"]


def test_publication_policy_rejects_mismatched_reviewed_switches(tmp_path: Path) -> None:
    release = tmp_path / "blueprints" / "release"
    shutil.copytree(ROOT / "blueprints" / "release", release)
    topology_path = release / "package-topology.toml"
    topology = tomllib.loads(topology_path.read_text(encoding="utf-8"))
    current = topology["publication_enabled"]
    topology_path.write_text(
        topology_path.read_text(encoding="utf-8").replace(
            f"publication_enabled = {str(current).lower()}",
            f"publication_enabled = {str(not current).lower()}",
            1,
        ),
        encoding="utf-8",
    )

    with pytest.raises(RuntimeError, match="publication gates must match"):
        PackagePublicationPolicy.load(tmp_path)


class _NotFound(Exception):
    pass


class _Paginator:
    def __init__(self, client):
        self.client = client

    def paginate(self, **kwargs):
        package = self.client.packages[(kwargs["repository"], kwargs["package"])]
        yield {
            "assets": [
                {"name": name, "hashes": {"SHA-256": digest}}
                for name, digest in package["assets"].items()
            ]
        }


@shaped("codeartifact")
class _CodeArtifact:
    exceptions = SimpleNamespace(ResourceNotFoundException=_NotFound)

    def __init__(self, candidate: PackageCandidate):
        assets = {asset.filename: asset.sha256 for asset in candidate.assets}
        self.packages = {
            ("harness-staging", candidate.name): {
                "version": candidate.version,
                "revision": "stage-revision",
                "assets": assets,
            }
        }
        self.copy_calls = []

    def get_repository_endpoint(self, **_kwargs):
        return {"repositoryEndpoint": "https://packages.example.test/pypi/"}

    def get_authorization_token(self, **_kwargs):
        return {"authorizationToken": "short-lived-token"}

    def describe_package_version(self, **kwargs):
        package = self.packages.get((kwargs["repository"], kwargs["package"]))
        if package is None:
            raise _NotFound
        return {
            "packageVersion": {
                "status": "Published",
                "revision": package["revision"],
            }
        }

    def get_paginator(self, operation):
        assert operation == "list_package_version_assets"
        return _Paginator(self)

    def copy_package_versions(self, **kwargs):
        self.copy_calls.append(kwargs)
        source = self.packages[(kwargs["sourceRepository"], kwargs["package"])]
        self.packages[(kwargs["destinationRepository"], kwargs["package"])] = {
            **source,
            "revision": "release-revision",
        }
        return {
            "successfulVersions": {
                source["version"]: {
                    "revision": "release-revision",
                    "status": "Published",
                }
            },
            "failedVersions": {},
        }


class _SessionFactory:
    def __init__(self, codeartifact):
        self.codeartifact = codeartifact
        self.assume_request = None
        self.assume_requests = []

    def __call__(self, **kwargs):
        if "aws_access_key_id" in kwargs:
            return SimpleNamespace(client=lambda service: self.codeartifact)

        def client(service):
            assert service == "sts"

            def assume_role(**request):
                self.assume_request = request
                self.assume_requests.append(request)
                return {
                    "Credentials": {
                        "AccessKeyId": "access",
                        "SecretAccessKey": "secret",
                        "SessionToken": "token",
                    }
                }

            return SimpleNamespace(assume_role=assume_role)

        return SimpleNamespace(client=client)


def test_promotion_copies_recorded_revision_without_rebuild(tmp_path: Path) -> None:
    candidate, publication, verifier = _signed_candidate(tmp_path)
    package = candidate.packages[0]
    policy = PackagePublicationPolicy(
        publication_enabled=True,
        stack_name="aigp-agentic-harness-packages",
        format="pypi",
        deployment_outputs_path=tmp_path / "outputs.json",
        candidate_manifest_path=tmp_path / "candidate.json",
        publication_evidence_directory=publication,
        promotion_evidence_directory=tmp_path,
        packages=(package.name,),
        signature_required=True,
        signing_provider="aws-kms",
        signing_key_arn=SIGNING_KEY_ARN,
        signing_region=REGION,
        allowed_signing_algorithms=("ECDSA_SHA_256",),
    )
    client = _CodeArtifact(package)
    sessions = _SessionFactory(client)
    published = publish_candidate(
        tmp_path,
        artifacts_directory=tmp_path,
        policy=policy,
        binding=_binding(),
        candidate=candidate,
        evidence_path=tmp_path / "publication.json",
        session_factory=sessions,
        command_runner=lambda *_args, **_kwargs: (_ for _ in ()).throw(
            AssertionError("existing exact staging assets must not be republished")
        ),
        signature_verifier=verifier,
    )
    evidence = promote_candidate(
        policy=policy,
        binding=_binding(),
        candidate=candidate,
        evidence_path=tmp_path / "promotion.json",
        session_factory=sessions,
        signature_verifier=verifier,
    )
    verified = verify_release_candidate(
        policy=policy,
        binding=_binding(),
        candidate=candidate,
        evidence_path=tmp_path / "verification.json",
        session_factory=sessions,
        signature_verifier=verifier,
    )

    assert published.operation == "publish"
    assert [request["SourceIdentity"] for request in sessions.assume_requests] == [
        "harness-package-publisher",
        "harness-package-promoter",
        "harness-package-reader",
    ]
    assert sessions.assume_request["RoleArn"].endswith("/harness-reader")
    assert sessions.assume_request["SourceIdentity"] == "harness-package-reader"
    assert sessions.assume_request["Tags"] == [{"Key": "harness-operation", "Value": "read"}]
    assert client.copy_calls[0]["versionRevisions"] == {"0.1.0": "stage-revision"}
    assert client.copy_calls[0]["allowOverwrite"] is False
    assert client.copy_calls[0]["includeFromUpstream"] is False
    assert evidence.packages[0]["release_revision"] == "release-revision"
    assert verified.packages[0]["release_revision"] == "release-revision"


def test_publication_invokes_subprocess_with_hermetic_credentials(
    tmp_path: Path,
    monkeypatch,
) -> None:
    candidate, publication, verifier = _signed_candidate(tmp_path)
    package = candidate.packages[0]
    policy = PackagePublicationPolicy(
        publication_enabled=True,
        stack_name="aigp-agentic-harness-packages",
        format="pypi",
        deployment_outputs_path=tmp_path / "outputs.json",
        candidate_manifest_path=tmp_path / "candidate.json",
        publication_evidence_directory=publication,
        promotion_evidence_directory=tmp_path,
        packages=(package.name,),
        signature_required=True,
        signing_provider="aws-kms",
        signing_key_arn=SIGNING_KEY_ARN,
        signing_region=REGION,
        allowed_signing_algorithms=("ECDSA_SHA_256",),
    )
    client = _CodeArtifact(package)
    client.packages.clear()
    sessions = _SessionFactory(client)
    calls = []
    monkeypatch.setenv("UNRELATED_PRIVATE_TOKEN", "must-not-propagate")
    monkeypatch.setenv("HOME", str(tmp_path / "caller-home"))

    def run(command, **kwargs):
        calls.append((command, kwargs))
        client.packages[("harness-staging", package.name)] = {
            "version": package.version,
            "revision": "stage-revision",
            "assets": {asset.filename: asset.sha256 for asset in package.assets},
        }

    publish_candidate(
        tmp_path,
        artifacts_directory=tmp_path,
        policy=policy,
        binding=_binding(),
        candidate=candidate,
        evidence_path=tmp_path / "publication.json",
        session_factory=sessions,
        command_runner=run,
        signature_verifier=verifier,
    )

    assert len(calls) == 1
    command, options = calls[0]
    assert command[:3] == ["uv", "publish", "--no-progress"]
    assert set(command[3:]) == {str(tmp_path / asset.filename) for asset in package.assets}
    assert options["cwd"] == tmp_path
    assert options["check"] is True
    assert options["env"]["UV_PUBLISH_USERNAME"] == "aws"
    assert options["env"]["UV_PUBLISH_PASSWORD"] == "short-lived-token"
    assert "UNRELATED_PRIVATE_TOKEN" not in options["env"]
    assert options["env"]["HOME"] != str(tmp_path / "caller-home")
    assert not Path(options["env"]["HOME"]).exists()
    assert options["env"]["AWS_CONFIG_FILE"] == os.devnull
    assert options["env"]["AWS_SHARED_CREDENTIALS_FILE"] == os.devnull


def test_delivery_cli_never_imports_testing_candidate_builder() -> None:
    delivery_cli = (
        ROOT / "sdk/delivery/src/agentic_harness_delivery/cli/manage_harness_packages.py"
    ).read_text(encoding="utf-8")
    testing_cli = (
        ROOT / "sdk/testing/src/agentic_harness_testing/publication/__main__.py"
    ).read_text(encoding="utf-8")

    assert "agentic_harness_testing" not in delivery_cli
    assert 'subparsers.add_parser("build"' not in delivery_cli
    assert '"candidate"' in testing_cli
    assert "certify_distributions" in testing_cli
