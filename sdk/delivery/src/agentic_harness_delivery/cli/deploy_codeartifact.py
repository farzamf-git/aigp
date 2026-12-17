"""Deploy the secured AIGP CodeArtifact package lifecycle."""

from __future__ import annotations

import argparse
from pathlib import Path

from agentic_harness_delivery.deployment.codeartifact import (
    CodeArtifactStackParameters,
    deploy_codeartifact_stack,
)


def main() -> int:
    """Parse deployment inputs and persist the generated output binding."""

    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--region", required=True)
    parser.add_argument("--environment", choices=("dev", "test", "staging", "prod"), default="prod")
    parser.add_argument("--stack-name", default="aigp-agentic-harness-packages")
    parser.add_argument("--domain-name", default="aigp-agentic-harness")
    parser.add_argument("--staging-repository", default="harness-staging")
    parser.add_argument("--release-repository", default="harness-release")
    parser.add_argument(
        "--package-kms-key-arn",
        default="",
        help="Optional existing key ARN; omitted to create the retained package key.",
    )
    parser.add_argument(
        "--audit-log-kms-key-arn",
        default="",
        help="Optional existing key ARN; omitted to create the retained audit key.",
    )
    parser.add_argument("--publisher-principal-arn", required=True)
    parser.add_argument("--promoter-principal-arn", required=True)
    parser.add_argument("--reader-principal-arn", required=True)
    parser.add_argument(
        "--github-oidc-provider-arn",
        default="",
        help="Optional existing token.actions.githubusercontent.com IAM OIDC provider ARN.",
    )
    parser.add_argument(
        "--consumer-name",
        required=True,
        help="Stable opaque name used for consumer attribution and session tags.",
    )
    parser.add_argument(
        "--github-repository",
        required=True,
        help="Exact private owner/repository allowed to assume the GitHub reader role.",
    )
    parser.add_argument(
        "--github-subject-prefix",
        required=True,
        help=(
            "Exact GitHub OIDC subject prefix; use the immutable "
            "repo:owner@id/repository@id form when enabled."
        ),
    )
    parser.add_argument(
        "--github-main-branch",
        default="main",
        help="Exact branch ref allowed in addition to pull_request subjects.",
    )
    parser.add_argument(
        "--consumer-codebuild-principal-arn",
        action="append",
        default=[],
        help=(
            "Exact consumer CodeBuild service-role ARN; repeat for each project "
            "that must consume AIGP packages."
        ),
    )
    parser.add_argument("--audit-log-retention-days", type=int, default=365)
    parser.add_argument(
        "--outputs",
        type=Path,
        default=Path("build/release/codeartifact-outputs.json"),
    )
    arguments = parser.parse_args()
    result, binding = deploy_codeartifact_stack(
        arguments.region,
        CodeArtifactStackParameters(
            package_kms_key_arn=arguments.package_kms_key_arn,
            audit_log_kms_key_arn=arguments.audit_log_kms_key_arn,
            publisher_principal_arn=arguments.publisher_principal_arn,
            promoter_principal_arn=arguments.promoter_principal_arn,
            reader_principal_arn=arguments.reader_principal_arn,
            github_oidc_provider_arn=arguments.github_oidc_provider_arn,
            consumer_name=arguments.consumer_name,
            github_repository=arguments.github_repository,
            github_subject_prefix=arguments.github_subject_prefix,
            github_main_branch=arguments.github_main_branch,
            consumer_codebuild_principal_arns=tuple(arguments.consumer_codebuild_principal_arn),
            environment_name=arguments.environment,
            domain_name=arguments.domain_name,
            staging_repository_name=arguments.staging_repository,
            release_repository_name=arguments.release_repository,
            audit_log_retention_days=arguments.audit_log_retention_days,
        ),
        stack_name=arguments.stack_name,
        outputs_path=arguments.outputs,
    )
    print(result.stack_name)
    print(arguments.outputs)
    print(binding.audit_log_group_name)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
