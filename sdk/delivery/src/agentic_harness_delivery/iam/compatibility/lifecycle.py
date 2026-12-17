"""Thin compatibility layer over ``IamLifecycleService``."""

from __future__ import annotations

from collections.abc import Iterable

from agentic_harness_delivery.deployment.console import StepError, hr
from agentic_harness_delivery.iam.contracts import RoleSpec
from agentic_harness_delivery.iam.documents import actions_of
from agentic_harness_delivery.iam.errors import IamProviderError, IamValidationError
from agentic_harness_delivery.iam.integrations import DeploymentConsoleReporter
from agentic_harness_delivery.iam.lifecycle import IamLifecycleService
from agentic_harness_delivery.iam.profiles import IamProfile
from agentic_harness_delivery.iam.providers import AwsIamProvider

WILDCARD = "*"
SSM_MANAGED_POLICY_ARN = "arn:aws:iam::aws:policy/AmazonSSMManagedInstanceCore"


def _provider(region: str) -> AwsIamProvider:
    """Build one operation-scoped provider for backward-compatible monkeypatching."""

    import boto3

    return AwsIamProvider(
        iam_client=boto3.client("iam", region_name=region),
        sts_client=boto3.client("sts", region_name=region),
    )


def _service(region: str) -> IamLifecycleService:
    return IamLifecycleService(
        _provider(region),
        profile=IamProfile.standard(),
        reporter=DeploymentConsoleReporter(),
    )


def _translate(error: IamProviderError | IamValidationError) -> StepError:
    remediation = getattr(error, "remediation", "review the IAM validation findings")
    return StepError(str(error), remediation)


def print_roles(specs: list[RoleSpec], *, title: str = "IAM roles") -> None:
    """Pretty-print an application-supplied role catalog."""

    reporter = DeploymentConsoleReporter()
    reporter.start(title, "every role the system uses and its allowed actions")
    for spec in specs:
        print(hr("─"))
        reporter.success(spec.name)
        print(f"    assumed by : {spec.assumed_by}")
        print(f"    about      : {spec.description}")
        actions = actions_of(spec)
        if actions:
            print("    allows     :")
            for action in actions:
                print(f"      - {action}")
        else:
            print("    allows     : (placeholder - no reviewed policy)")
    print(hr())


def resolve_role_arn(role_name: str, region: str, *, remediation: str | None = None) -> str:
    """Resolve a role ARN while preserving the legacy actionable error."""

    try:
        return _service(region).resolve_role_arn(role_name)
    except IamProviderError as error:
        raise StepError(
            f"required IAM role not found: {role_name}",
            remediation or error.remediation,
        ) from error


def create_role(spec: RoleSpec, region: str) -> str:
    """Converge one role and return its ARN, or ``""`` for a placeholder."""

    try:
        return _service(region).apply_role(spec).role_arn or ""
    except (IamProviderError, IamValidationError) as error:
        raise _translate(error) from error


def create_all(specs: Iterable[RoleSpec], region: str) -> list[str]:
    """Converge an application-supplied role catalog."""

    try:
        return _service(region).apply_catalog(tuple(specs))
    except (IamProviderError, IamValidationError) as error:
        raise _translate(error) from error


def delete_role(name: str, region: str) -> None:
    """Delete one role idempotently."""

    try:
        _service(region).delete_role(name)
    except IamProviderError as error:
        raise _translate(error) from error


def ensure_instance_profile(role_name: str, region: str) -> str:
    """Ensure a same-name EC2 instance profile."""

    try:
        return _service(region).ensure_instance_profile(role_name)
    except IamProviderError as error:
        raise _translate(error) from error


def delete_instance_profile(name: str, region: str) -> None:
    """Delete one instance profile idempotently."""

    try:
        _service(region).delete_instance_profile(name)
    except IamProviderError as error:
        raise _translate(error) from error


def attach_managed_policy(role_name: str, policy_arn: str, region: str) -> None:
    """Attach one managed policy."""

    try:
        _service(region).attach_managed_policy(role_name, policy_arn)
    except IamProviderError as error:
        raise _translate(error) from error


def attach_ssm_core(role_name: str, region: str) -> None:
    """Attach the SSM Session Manager core policy."""

    attach_managed_policy(role_name, SSM_MANAGED_POLICY_ARN, region)
