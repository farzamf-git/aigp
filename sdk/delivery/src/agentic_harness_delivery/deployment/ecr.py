"""ECR repository provisioning and image build/push.

``ensure_ecr_repository`` idempotently creates (or reuses) an ECR repository and
returns its URI. ``build_and_push_image`` logs in to the registry, builds an
ARM64 (or configurable platform) image, and pushes it — parameterized on the
container CLI so it works with docker, ``colima nerdctl``, ``nerdctl``, or any
compatible tool.

Neither helper knows an application's repository name; the caller supplies it.
boto3 is imported lazily; subprocess is used for the container build so nothing
runs at import time.
"""

from __future__ import annotations

import subprocess
from collections.abc import Sequence

from agentic_harness.shared.config import AwsEnvironment, as_region
from agentic_harness_delivery.deployment.console import StepError, ok


def ensure_ecr_repository(
    repo_name: str,
    region: str | AwsEnvironment,
    *,
    kms_key_arn: str | None = None,
    scan_on_push: bool = True,
    client_factory=None,
) -> str:
    """Ensure an ECR repository exists; return its repository URI (idempotent).

    ``region`` may be a region string or an :class:`AwsEnvironment`. If
    ``kms_key_arn`` is given the repository is encrypted with that CMK, otherwise
    AES256. A pre-existing repository is reused (its URI is returned).
    """
    region = as_region(region)
    if client_factory is not None:
        client = client_factory(region)
    else:
        import boto3

        client = boto3.client("ecr", region_name=region)

    from botocore.exceptions import BotoCoreError, ClientError

    try:
        existing = client.describe_repositories(repositoryNames=[repo_name])
        repos = existing.get("repositories", [])
        if repos:
            return repos[0]["repositoryUri"]
    except client.exceptions.RepositoryNotFoundException:
        pass
    except (ClientError, BotoCoreError) as e:
        raise StepError(
            f"could not describe ECR repository '{repo_name}': {e}",
            "check region + ecr:DescribeRepositories permission",
        ) from e

    encryption = (
        {"encryptionType": "KMS", "kmsKey": kms_key_arn}
        if kms_key_arn
        else {"encryptionType": "AES256"}
    )
    try:
        created = client.create_repository(
            repositoryName=repo_name,
            imageScanningConfiguration={"scanOnPush": scan_on_push},
            encryptionConfiguration=encryption,
        )
        ok(f"created ECR repository '{repo_name}'")
        return created["repository"]["repositoryUri"]
    except client.exceptions.RepositoryAlreadyExistsException:
        # Raced with a concurrent create; describe to get the URI.
        repos = client.describe_repositories(repositoryNames=[repo_name]).get("repositories", [])
        return repos[0]["repositoryUri"]
    except (ClientError, BotoCoreError) as e:
        raise StepError(
            f"could not create ECR repository '{repo_name}': {e}",
            "check ecr:CreateRepository permission",
        ) from e


def build_and_push_image(
    ecr_uri: str,
    region: str | AwsEnvironment,
    *,
    account_id: str,
    context_dir: str,
    tag: str = "latest",
    platform: str = "linux/arm64",
    container_cli: Sequence[str] = ("docker",),
    dockerfile: str | None = None,
) -> str:
    """Log in to ECR, build the image, and push it. Return the pushed image ref.

    ``region`` may be a region string or an :class:`AwsEnvironment`.
    ``container_cli`` is the base command for the container tool, e.g.
    ``("docker",)`` or ``("colima", "nerdctl")``. The build runs in
    ``context_dir`` with the given ``platform``; ``dockerfile`` overrides the
    default Dockerfile lookup when set.
    """
    region = as_region(region)
    registry = f"{account_id}.dkr.ecr.{region}.amazonaws.com"
    image_ref = f"{ecr_uri}:{tag}"
    cli = list(container_cli)

    login = subprocess.run(
        ["aws", "ecr", "get-login-password", "--region", region],
        cwd=context_dir,
        capture_output=True,
        text=True,
    )
    if login.returncode != 0:
        raise StepError("ecr login failed", login.stderr.strip()[:160])

    build_cmd = [*cli, "build", "--platform", platform, "-t", image_ref]
    if dockerfile:
        build_cmd += ["-f", dockerfile]
    build_cmd.append(".")

    steps: list[tuple[list[str], str]] = [
        (
            [*cli, "login", "--username", "AWS", "--password-stdin", registry],
            "ecr login",
        ),
        (build_cmd, "image build"),
        ([*cli, "push", image_ref], "push to ECR"),
    ]
    for cmd, label in steps:
        stdin = login.stdout if label == "ecr login" else None
        proc = subprocess.run(cmd, cwd=context_dir, input=stdin, capture_output=True, text=True)
        if proc.returncode != 0:
            raise StepError(
                f"{label} failed: {(proc.stderr or proc.stdout).strip()[:160]}",
                "ensure the container tool is running and the ECR repo exists",
            )
        ok(f"{label} done")
    return image_ref
