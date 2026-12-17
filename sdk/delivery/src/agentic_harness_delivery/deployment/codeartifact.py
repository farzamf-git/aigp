"""Validated deployment boundary for the AIGP CodeArtifact lifecycle."""

from __future__ import annotations

import json
import re
from dataclasses import asdict, dataclass
from datetime import UTC, datetime
from importlib.resources import as_file, files
from pathlib import Path
from typing import Literal

STACK_NAME = "aigp-agentic-harness-packages"
_TEMPLATE = "templates/codeartifact.yaml"
_ROLE_ARN = re.compile(r"^arn:(aws|aws-us-gov|aws-cn):iam::([0-9]{12}):role/[A-Za-z0-9+=,.@_/-]+$")
_GITHUB_OIDC_PROVIDER_ARN = re.compile(
    r"^arn:(aws|aws-us-gov|aws-cn):iam::([0-9]{12}):"
    r"oidc-provider/token\.actions\.githubusercontent\.com$"
)
_GITHUB_REPOSITORY = re.compile(r"^[A-Za-z0-9_.-]+/[A-Za-z0-9_.-]+$")
_GITHUB_SUBJECT_PREFIX = re.compile(
    r"^repo:(?P<owner>[A-Za-z0-9_.-]+)(?:@[0-9]+)?/"
    r"(?P<repository>[A-Za-z0-9_.-]+)(?:@[0-9]+)?$"
)
_GITHUB_BRANCH = re.compile(r"^[A-Za-z0-9._/-]+$")
_KMS_KEY_ARN = re.compile(
    r"^arn:(aws|aws-us-gov|aws-cn):kms:([a-z0-9-]+):([0-9]{12}):key/[A-Za-z0-9-]+$"
)
_REQUIRED_OUTPUTS = frozenset(
    {
        "AccountId",
        "Region",
        "DomainName",
        "DomainArn",
        "DomainOwner",
        "StagingRepositoryName",
        "StagingRepositoryArn",
        "ReleaseRepositoryName",
        "ReleaseRepositoryArn",
        "PackageGroupArn",
        "ReleaseSigningKeyArn",
        "PublisherRoleArn",
        "PromoterRoleArn",
        "ReaderRoleArn",
        "GitHubOidcProviderArn",
        "GitHubActionsReaderRoleArn",
        "ConsumerCodeBuildReaderRoleArn",
        "AuditLogGroupName",
        "AuditLogGroupArn",
    }
)


def _template_resource():
    """Resolve the packaged template, with a source-checkout development fallback."""

    packaged = files("agentic_harness_delivery").joinpath(_TEMPLATE)
    if packaged.is_file():
        return packaged
    for candidate in Path(__file__).resolve().parents:
        checkout_template = candidate / "infra/cloudformation/delivery/codeartifact.yaml"
        if checkout_template.is_file():
            return checkout_template
    raise RuntimeError("the AIGP CodeArtifact CloudFormation template is unavailable")


@dataclass(frozen=True, slots=True)
class CodeArtifactStackParameters:
    """Inputs for the retained private AIGP package lifecycle."""

    publisher_principal_arn: str
    promoter_principal_arn: str
    reader_principal_arn: str
    consumer_name: str
    github_repository: str
    github_subject_prefix: str
    github_oidc_provider_arn: str = ""
    github_main_branch: str = "main"
    consumer_codebuild_principal_arns: tuple[str, ...] = ()
    package_kms_key_arn: str = ""
    audit_log_kms_key_arn: str = ""
    environment_name: Literal["dev", "test", "staging", "prod"] = "prod"
    domain_name: str = "aigp-agentic-harness"
    staging_repository_name: str = "harness-staging"
    release_repository_name: str = "harness-release"
    audit_log_retention_days: int = 365

    def validate(self, *, region: str) -> None:
        """Reject unsafe or internally inconsistent deployment inputs."""

        if self.environment_name not in {"dev", "test", "staging", "prod"}:
            raise ValueError("unsupported CodeArtifact environment")
        if not re.fullmatch(r"[a-z][a-z0-9-]{0,48}[a-z0-9]", self.domain_name):
            raise ValueError("CodeArtifact domain name is invalid")
        repository_pattern = r"[A-Za-z0-9][A-Za-z0-9._-]{1,99}"
        for label, value in (
            ("staging", self.staging_repository_name),
            ("release", self.release_repository_name),
        ):
            if re.fullmatch(repository_pattern, value) is None:
                raise ValueError(f"{label} CodeArtifact repository name is invalid")
        if self.staging_repository_name == self.release_repository_name:
            raise ValueError("staging and release repositories must be distinct")
        key_bindings = (
            ("package", self.package_kms_key_arn),
            ("audit", self.audit_log_kms_key_arn),
        )
        key_accounts: set[str] = set()
        for label, arn in key_bindings:
            if not arn:
                continue
            match = _KMS_KEY_ARN.fullmatch(arn)
            if match is None:
                raise ValueError(f"{label} KMS key ARN must be an exact key ARN")
            if match.group(2) != region:
                raise ValueError(f"{label} KMS key must be in the deployment Region")
            key_accounts.add(match.group(3))
        bootstrap_principals = (
            ("publisher", self.publisher_principal_arn),
            ("promoter", self.promoter_principal_arn),
            ("reader", self.reader_principal_arn),
        )
        principal_accounts: set[str] = set()
        for label, arn in bootstrap_principals:
            match = _ROLE_ARN.fullmatch(arn)
            if match is None:
                raise ValueError(f"{label} principal must be an exact IAM role ARN")
            principal_accounts.add(match.group(2))
        if len(principal_accounts) != 1:
            raise ValueError("CodeArtifact bootstrap principals must use one AWS account")
        account_id = next(iter(principal_accounts))
        if (
            re.fullmatch(r"[a-z][a-z0-9-]*[a-z0-9]", self.consumer_name) is None
            or not 2 <= len(self.consumer_name) <= 32
        ):
            raise ValueError("consumer name is invalid")
        for index, arn in enumerate(self.consumer_codebuild_principal_arns, start=1):
            match = _ROLE_ARN.fullmatch(arn)
            if match is None:
                raise ValueError(f"consumer CodeBuild reader {index} must be an exact IAM role ARN")
            if match.group(2) != account_id:
                raise ValueError(f"consumer CodeBuild reader {index} must use the package account")
        if self.github_oidc_provider_arn:
            provider = _GITHUB_OIDC_PROVIDER_ARN.fullmatch(self.github_oidc_provider_arn)
            if provider is None:
                raise ValueError(
                    "GitHub OIDC provider must be the exact token.actions.githubusercontent.com ARN"
                )
            if provider.group(2) != account_id:
                raise ValueError("GitHub OIDC provider must use the package account")
        if _GITHUB_REPOSITORY.fullmatch(self.github_repository) is None:
            raise ValueError("GitHub repository must be an exact owner/repository name")
        subject = _GITHUB_SUBJECT_PREFIX.fullmatch(self.github_subject_prefix)
        if subject is None:
            raise ValueError("GitHub subject prefix is invalid")
        subject_repository = f"{subject.group('owner')}/{subject.group('repository')}"
        if subject_repository != self.github_repository:
            raise ValueError("GitHub subject prefix must identify the configured repository")
        if _GITHUB_BRANCH.fullmatch(self.github_main_branch) is None:
            raise ValueError("GitHub main branch is invalid")
        if key_accounts and key_accounts != {account_id}:
            raise ValueError("CodeArtifact keys and trusted principals must use one AWS account")
        if self.audit_log_retention_days not in {
            30,
            60,
            90,
            120,
            150,
            180,
            365,
            400,
            545,
            731,
            1096,
            1827,
            2192,
            2557,
            2922,
            3288,
            3653,
        }:
            raise ValueError("unsupported CloudWatch Logs retention")

    def to_cloudformation_parameters(self, *, region: str) -> dict[str, str]:
        """Render validated CloudFormation parameter strings."""

        self.validate(region=region)
        return {
            "EnvironmentName": self.environment_name,
            "DomainName": self.domain_name,
            "StagingRepositoryName": self.staging_repository_name,
            "ReleaseRepositoryName": self.release_repository_name,
            "PackageKmsKeyArn": self.package_kms_key_arn,
            "AuditLogKmsKeyArn": self.audit_log_kms_key_arn,
            "PublisherPrincipalArn": self.publisher_principal_arn,
            "PromoterPrincipalArn": self.promoter_principal_arn,
            "ReaderPrincipalArn": self.reader_principal_arn,
            "GitHubOidcProviderArn": self.github_oidc_provider_arn,
            "ConsumerName": self.consumer_name,
            "GitHubSubjectPrefix": self.github_subject_prefix,
            "GitHubMainBranch": self.github_main_branch,
            "ConsumerCodeBuildPrincipalArns": ",".join(self.consumer_codebuild_principal_arns),
            "AuditLogRetentionDays": str(self.audit_log_retention_days),
        }


@dataclass(frozen=True, slots=True)
class CodeArtifactDeploymentBinding:
    """Generated non-secret binding between release tooling and one stack."""

    schema_version: str
    stack_name: str
    generated_at: str
    account_id: str
    region: str
    domain_name: str
    domain_arn: str
    domain_owner: str
    staging_repository_name: str
    staging_repository_arn: str
    release_repository_name: str
    release_repository_arn: str
    package_group_arn: str
    release_signing_key_arn: str
    publisher_role_arn: str
    promoter_role_arn: str
    reader_role_arn: str
    github_oidc_provider_arn: str
    github_actions_reader_role_arn: str
    consumer_codebuild_reader_role_arn: str
    audit_log_group_name: str
    audit_log_group_arn: str

    @classmethod
    def from_stack_outputs(
        cls,
        *,
        stack_name: str,
        outputs: dict[str, str],
    ) -> CodeArtifactDeploymentBinding:
        """Build a fail-closed binding from the complete output contract."""

        missing = sorted(_REQUIRED_OUTPUTS - outputs.keys())
        if missing:
            raise RuntimeError(
                "CodeArtifact deployment outputs are incomplete: " + ", ".join(missing)
            )
        if outputs["AccountId"] != outputs["DomainOwner"]:
            raise RuntimeError("CodeArtifact domain owner does not match the stack account")
        binding = cls(
            schema_version="3",
            stack_name=stack_name,
            generated_at=datetime.now(UTC).isoformat(),
            account_id=outputs["AccountId"],
            region=outputs["Region"],
            domain_name=outputs["DomainName"],
            domain_arn=outputs["DomainArn"],
            domain_owner=outputs["DomainOwner"],
            staging_repository_name=outputs["StagingRepositoryName"],
            staging_repository_arn=outputs["StagingRepositoryArn"],
            release_repository_name=outputs["ReleaseRepositoryName"],
            release_repository_arn=outputs["ReleaseRepositoryArn"],
            package_group_arn=outputs["PackageGroupArn"],
            release_signing_key_arn=outputs["ReleaseSigningKeyArn"],
            publisher_role_arn=outputs["PublisherRoleArn"],
            promoter_role_arn=outputs["PromoterRoleArn"],
            reader_role_arn=outputs["ReaderRoleArn"],
            github_oidc_provider_arn=outputs["GitHubOidcProviderArn"],
            github_actions_reader_role_arn=outputs["GitHubActionsReaderRoleArn"],
            consumer_codebuild_reader_role_arn=outputs["ConsumerCodeBuildReaderRoleArn"],
            audit_log_group_name=outputs["AuditLogGroupName"],
            audit_log_group_arn=outputs["AuditLogGroupArn"],
        )
        binding.validate()
        return binding

    @classmethod
    def load(cls, path: Path) -> CodeArtifactDeploymentBinding:
        """Load and validate a generated deployment binding."""

        if not path.is_file():
            raise RuntimeError(
                f"CodeArtifact deployment outputs are unavailable: {path}; deploy first"
            )
        raw = json.loads(path.read_text(encoding="utf-8"))
        if not isinstance(raw, dict):
            raise RuntimeError("CodeArtifact deployment binding must be a JSON object")
        binding = cls(**raw)
        binding.validate()
        return binding

    def validate(self) -> None:
        """Verify that all references belong to one account and Region."""

        if self.schema_version != "3":
            raise RuntimeError("unsupported CodeArtifact deployment binding schema")
        if not re.fullmatch(r"[0-9]{12}", self.account_id):
            raise RuntimeError("CodeArtifact deployment account is invalid")
        if self.domain_owner != self.account_id:
            raise RuntimeError("CodeArtifact domain owner does not match the deployment account")
        prefix = "arn:"
        for label, arn in (
            ("domain", self.domain_arn),
            ("staging repository", self.staging_repository_arn),
            ("release repository", self.release_repository_arn),
            ("package group", self.package_group_arn),
            ("release signing key", self.release_signing_key_arn),
            ("publisher role", self.publisher_role_arn),
            ("promoter role", self.promoter_role_arn),
            ("reader role", self.reader_role_arn),
            ("GitHub OIDC provider", self.github_oidc_provider_arn),
            ("GitHub Actions reader role", self.github_actions_reader_role_arn),
            ("audit log group", self.audit_log_group_arn),
        ):
            if not arn.startswith(prefix) or f":{self.account_id}:" not in arn:
                raise RuntimeError(f"{label} ARN is not owned by the deployment account")
        if self.consumer_codebuild_reader_role_arn and (
            not self.consumer_codebuild_reader_role_arn.startswith(prefix)
            or f":{self.account_id}:" not in self.consumer_codebuild_reader_role_arn
        ):
            raise RuntimeError(
                "consumer CodeBuild reader role ARN is not owned by the deployment account"
            )
        if _GITHUB_OIDC_PROVIDER_ARN.fullmatch(self.github_oidc_provider_arn) is None:
            raise RuntimeError("GitHub OIDC provider ARN is invalid")
        for arn in (
            self.domain_arn,
            self.staging_repository_arn,
            self.release_repository_arn,
            self.package_group_arn,
            self.audit_log_group_arn,
        ):
            if f":{self.region}:" not in arn:
                raise RuntimeError("regional CodeArtifact binding ARN uses another Region")
        signing_key = _KMS_KEY_ARN.fullmatch(self.release_signing_key_arn)
        if (
            signing_key is None
            or signing_key.group(2) != self.region
            or signing_key.group(3) != self.account_id
        ):
            raise RuntimeError("release signing key must be an account-owned regional KMS key")

    def write(self, path: Path) -> Path:
        """Write the non-secret binding atomically."""

        self.validate()
        path.parent.mkdir(parents=True, exist_ok=True)
        temporary = path.with_suffix(path.suffix + ".tmp")
        temporary.write_text(
            json.dumps(asdict(self), indent=2, sort_keys=True) + "\n",
            encoding="utf-8",
        )
        temporary.replace(path)
        return path


def deploy_codeartifact_stack(
    region: str,
    parameters: CodeArtifactStackParameters,
    *,
    stack_name: str = STACK_NAME,
    outputs_path: Path = Path("build/release/codeartifact-outputs.json"),
    deployer=None,
):
    """Deploy CodeArtifact and persist its complete non-secret output binding."""

    parameters.validate(region=region)
    if deployer is None:
        from agentic_harness_delivery.deployment import CloudFormationDeployer

        deployer = CloudFormationDeployer(
            region,
            default_capabilities=("CAPABILITY_NAMED_IAM",),
            default_tags={
                "product": "agentic-harness",
                "component": "package-registry",
                "environment": parameters.environment_name,
            },
        )
    template = _template_resource()
    with as_file(template) as template_path:
        result = deployer.deploy(
            stack_name,
            template_path=str(template_path),
            parameters=parameters.to_cloudformation_parameters(region=region),
            capabilities=("CAPABILITY_NAMED_IAM",),
        )
    binding = CodeArtifactDeploymentBinding.from_stack_outputs(
        stack_name=result.stack_name,
        outputs=result.outputs,
    )
    binding.write(outputs_path)
    return result, binding


__all__ = [
    "CodeArtifactDeploymentBinding",
    "CodeArtifactStackParameters",
    "STACK_NAME",
    "deploy_codeartifact_stack",
]
