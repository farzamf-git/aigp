"""Build, scan, sign, and describe immutable governed runtime images.

This optional AWS adapter owns Docker builds, ECR publication, Amazon
Inspector SBOM and registry scan evidence, and ECR managed signing backed by
AWS Signer. Applications supply image definitions and optional preparation
hooks without reimplementing the provider lifecycle.
"""

from __future__ import annotations

import base64
import json
import os
import re
import subprocess
import time
from collections.abc import Callable, Mapping, Sequence
from contextlib import nullcontext
from dataclasses import asdict, dataclass
from pathlib import Path
from typing import Any

from agentic_harness.shared.contracts import DeployableImageRequirement
from agentic_harness_delivery.ci.evidence.workspace import ReleaseEvidenceWorkspace
from agentic_harness_delivery.ci.gates import ArtifactSourceAttestation
from agentic_harness_delivery.ci.integrations.aws.provenance import (
    OciBuildProvenance,
    describe_build_inputs,
)

_SHA256_DIGEST = re.compile(r"^sha256:[0-9a-f]{64}$")
_GIT_REVISION = re.compile(r"^[0-9a-f]{40}$")
_BUILDKIT_SECRET_ID = re.compile(r"^[A-Za-z0-9][A-Za-z0-9_.-]{0,127}$")
_ENVIRONMENT_VARIABLE = re.compile(r"^[A-Za-z_][A-Za-z0-9_]*$")
_TERMINAL_SIGNING_FAILURES = frozenset({"FAILED"})
_PENDING_INSPECTOR_REASONS = frozenset(
    {"PENDING_INITIAL_SCAN", "PENDING_REVIVAL_SCAN", "SCAN_IN_PROGRESS"}
)
_BLOCKING_INSPECTOR_SEVERITIES = frozenset({"CRITICAL", "HIGH"})
_MAX_COMMAND_DIAGNOSTIC_CHARACTERS = 64_000


@dataclass(frozen=True)
class RuntimeImageSpec:
    """One independently deployable governed runtime image."""

    name: str
    owner: str
    dockerfile: str
    platform: str
    required_build_arguments: tuple[str, ...]
    preparation_ref: str | None = None

    @classmethod
    def from_requirement(
        cls,
        requirement: DeployableImageRequirement,
    ) -> RuntimeImageSpec:
        """Adapt one portable AIGP image requirement to the AWS build."""

        return cls(
            name=requirement.name,
            owner=requirement.owner,
            dockerfile=requirement.dockerfile,
            platform=requirement.platform,
            required_build_arguments=requirement.required_build_arguments,
            preparation_ref=requirement.preparation_ref,
        )


@dataclass(frozen=True)
class PublishedImage:
    """Content-addressed image and its portable evidence files."""

    name: str
    owner: str
    repository: str
    tag: str
    digest: str
    uri: str
    platform: str
    image_evidence: str
    sbom: str
    inspector_scan: str
    ecr_scan: str
    signature: str


@dataclass(frozen=True)
class ImagePreparationEvidence:
    """Trusted source evidence returned by an image preparation context."""

    artifact_sources: tuple[ArtifactSourceAttestation, ...] = ()


CommandRunner = Callable[..., subprocess.CompletedProcess[str]]
ImagePreparation = Callable[[RuntimeImageSpec], Any]
SbomScanner = Callable[[Path, Path], Any]


def _scan_prepared_sbom(
    *,
    scan_sbom: SbomScanner,
    sbom_path: Path,
    output_path: Path,
    client: Any,
    preparation_evidence: ImagePreparationEvidence | None,
) -> Any:
    """Invoke the scanner with preparation provenance when it exists."""

    scan_arguments: dict[str, Any] = {"client": client}
    if preparation_evidence is not None and preparation_evidence.artifact_sources:
        scan_arguments["artifact_sources"] = preparation_evidence.artifact_sources
    return scan_sbom(sbom_path, output_path, **scan_arguments)


def _buildkit_secret_env_options(
    secret_environment_variables: Mapping[str, str],
    *,
    environment: Mapping[str, str],
    build_argument_names: frozenset[str],
) -> tuple[str, ...]:
    """Render value-free BuildKit secret flags after fail-closed validation.

    The mapping is ``BuildKit secret ID -> host environment variable name``.
    Values are deliberately never read: Docker BuildKit obtains each value
    directly from the named process environment variable.
    """

    options: list[str] = []
    for secret_id, environment_variable in sorted(secret_environment_variables.items()):
        if not _BUILDKIT_SECRET_ID.fullmatch(secret_id):
            raise RuntimeError(
                "OCI BuildKit secret IDs must contain only letters, digits, '.', '_', or '-' "
                "and be at most 128 characters"
            )
        if not _ENVIRONMENT_VARIABLE.fullmatch(environment_variable):
            raise RuntimeError(
                f"OCI BuildKit secret {secret_id!r} has an invalid environment-variable name"
            )
        if environment_variable not in environment:
            raise RuntimeError(
                f"OCI BuildKit secret {secret_id!r} requires environment variable "
                f"{environment_variable!r}"
            )
        if environment_variable in build_argument_names:
            raise RuntimeError(
                f"OCI BuildKit secret environment variable {environment_variable!r} "
                "must not also be a build argument"
            )
        options.extend(("--secret", f"id={secret_id},env={environment_variable}"))
    return tuple(options)


def image_specs_from_requirements(
    requirements: Sequence[DeployableImageRequirement],
    *,
    repository_root: Path,
) -> tuple[RuntimeImageSpec, ...]:
    """Validate and aggregate reusable image requirements for one workload."""

    by_name: dict[str, DeployableImageRequirement] = {}
    root = repository_root.resolve()
    for requirement in requirements:
        existing = by_name.get(requirement.name)
        if existing is not None and existing != requirement:
            raise ValueError(f"image {requirement.name!r} has conflicting AIGP requirements")
        by_name[requirement.name] = requirement

        dockerfile = (root / requirement.dockerfile).resolve()
        if not dockerfile.is_relative_to(root) or not dockerfile.is_file():
            raise ValueError(
                f"image {requirement.name!r} Dockerfile is unavailable or outside the repository"
            )
        source = dockerfile.read_text(encoding="utf-8")
        missing_arguments = tuple(
            argument
            for argument in requirement.required_build_arguments
            if not re.search(rf"(?m)^ARG[ \t]+{re.escape(argument)}(?:[ \t]*=|[ \t]*$)", source)
        )
        if missing_arguments:
            raise ValueError(
                f"image {requirement.name!r} is missing required build arguments: "
                + ", ".join(missing_arguments)
            )

    return tuple(RuntimeImageSpec.from_requirement(by_name[name]) for name in sorted(by_name))


def _run(
    command: Sequence[str],
    *,
    cwd: Path,
    runner: CommandRunner = subprocess.run,
    input_text: str | None = None,
) -> str:
    try:
        result = runner(
            list(command),
            cwd=cwd,
            check=True,
            capture_output=True,
            text=True,
            input=input_text,
        )
    except subprocess.CalledProcessError as error:
        stdout = str(error.stdout or error.output or "")
        stderr = str(error.stderr or "")
        diagnostic = (
            f"command failed with exit status {error.returncode}: {command[0]}\n"
            f"\n[stdout]\n{stdout}\n"
            f"\n[stderr]\n{stderr}"
        )
        if len(diagnostic) > _MAX_COMMAND_DIAGNOSTIC_CHARACTERS:
            diagnostic = (
                "[TRUNCATED TO FINAL COMMAND OUTPUT]\n"
                + diagnostic[-_MAX_COMMAND_DIAGNOSTIC_CHARACTERS:]
            )
        raise RuntimeError(diagnostic) from error
    return result.stdout.strip()


def _relative(path: Path, root: Path) -> str:
    resolved = path.resolve()
    root = root.resolve()
    if not resolved.is_relative_to(root):
        raise RuntimeError(f"OCI evidence is outside the release bundle: {path}")
    return resolved.relative_to(root).as_posix()


def _login_ecr(*, ecr: Any, repository_uri: str, runner: CommandRunner, root: Path) -> None:
    authorization = ecr.get_authorization_token()["authorizationData"][0]
    token = base64.b64decode(authorization["authorizationToken"]).decode("utf-8")
    username, password = token.split(":", 1)
    registry = repository_uri.split("/", 1)[0]
    _run(
        ("docker", "login", "--username", username, "--password-stdin", registry),
        cwd=root,
        runner=runner,
        input_text=password,
    )


def _verify_managed_signing(*, ecr: Any, repository_name: str, profile_arn: str) -> None:
    """Fail closed unless deployment configured the exact repository rule."""

    configured = ecr.get_signing_configuration().get("signingConfiguration", {})
    rules = configured.get("rules", ())
    if not any(
        rule.get("signingProfileArn") == profile_arn
        and any(
            item.get("filter") == repository_name and item.get("filterType") == "WILDCARD_MATCH"
            for item in rule.get("repositoryFilters", ())
        )
        for rule in rules
    ):
        raise RuntimeError("ECR did not retain the required managed signing rule")


def _verify_enhanced_scanning(*, ecr: Any, repository_name: str) -> None:
    """Fail closed unless deployment retained exact-repository enhanced scanning."""

    configured = ecr.get_registry_scanning_configuration().get("scanningConfiguration", {})
    release_filter = {"filter": repository_name, "filterType": "WILDCARD"}
    if configured.get("scanType") != "ENHANCED" or not any(
        rule.get("scanFrequency") == "CONTINUOUS_SCAN"
        and release_filter in (rule.get("repositoryFilters") or ())
        for rule in configured.get("rules", ())
    ):
        raise RuntimeError("ECR did not retain enhanced scanning for the release repository")


def _resolve_digest(*, ecr: Any, repository_name: str, tag: str) -> str:
    details = ecr.describe_images(
        repositoryName=repository_name,
        imageIds=[{"imageTag": tag}],
    ).get("imageDetails", ())
    if len(details) != 1:
        raise RuntimeError(f"ECR did not resolve exactly one image for tag {tag!r}")
    digest = str(details[0].get("imageDigest") or "")
    if not _SHA256_DIGEST.fullmatch(digest):
        raise RuntimeError(f"ECR returned an invalid immutable digest for tag {tag!r}")
    return digest


def _ensure_tag_available(*, ecr: Any, repository_name: str, tag: str) -> None:
    """Fail closed when an execution-unique candidate tag already exists."""

    try:
        details = ecr.describe_images(
            repositoryName=repository_name,
            imageIds=[{"imageTag": tag}],
        ).get("imageDetails", ())
    except Exception as error:  # noqa: BLE001 - normalize the generated SDK exception.
        response = getattr(error, "response", {})
        code = str(response.get("Error", {}).get("Code", ""))
        if code in {"ImageNotFoundException", "RepositoryNotFoundException"}:
            return
        raise
    if not details:
        return
    raise RuntimeError(
        f"execution-unique ECR candidate tag already exists: {tag!r}; "
        "refusing to trust or replace an unrelated image"
    )


def _verify_local_image_labels(
    *,
    tagged_uri: str,
    source_revision: str,
    build_ref: str,
    root: Path,
    runner: CommandRunner,
) -> None:
    """Require the local image to retain the exact source and execution labels."""

    raw = _run(
        (
            "docker",
            "image",
            "inspect",
            "--format",
            "{{json .Config.Labels}}",
            tagged_uri,
        ),
        cwd=root,
        runner=runner,
    )
    try:
        labels = json.loads(raw)
    except json.JSONDecodeError as error:
        raise RuntimeError("Docker did not return valid OCI image labels") from error
    if (
        not isinstance(labels, Mapping)
        or labels.get("org.opencontainers.image.revision") != source_revision
        or labels.get("io.agentic.build.ref") != build_ref
    ):
        raise RuntimeError("local OCI image labels do not match the current release execution")


def _inspector_pages(
    *,
    inspector2: Any,
    operation_name: str,
    result_key: str,
    filter_criteria: Mapping[str, Any],
) -> list[dict[str, Any]]:
    paginator = inspector2.get_paginator(operation_name)
    return [
        item
        for page in paginator.paginate(filterCriteria=filter_criteria)
        for item in page.get(result_key, ())
    ]


def _wait_for_inspector_scan(
    *,
    inspector2: Any,
    repository_arn: str,
    repository_name: str,
    digest: str,
    timeout_seconds: int,
    sleep: Callable[[float], None],
) -> dict[str, Any]:
    """Return exact-image Amazon Inspector coverage and findings evidence."""

    arn_parts = repository_arn.split(":", 5)
    if len(arn_parts) != 6 or not re.fullmatch(r"\d{12}", arn_parts[4]):
        raise RuntimeError("release ECR repository ARN does not contain an AWS account ID")
    aws_account_id = arn_parts[4]
    resource_id = f"{repository_arn}/{digest}"
    coverage_filter = {
        "resourceType": [{"comparison": "EQUALS", "value": "AWS_ECR_CONTAINER_IMAGE"}],
        "resourceId": [{"comparison": "EQUALS", "value": resource_id}],
        "ecrRepositoryName": [{"comparison": "EQUALS", "value": repository_name}],
    }
    deadline = time.monotonic() + timeout_seconds
    while time.monotonic() < deadline:
        covered = _inspector_pages(
            inspector2=inspector2,
            operation_name="list_coverage",
            result_key="coveredResources",
            filter_criteria=coverage_filter,
        )
        if len(covered) > 1:
            raise RuntimeError("Inspector returned duplicate coverage for the exact image")
        if covered:
            coverage = covered[0]
            status = str(coverage.get("scanStatus", {}).get("statusCode") or "").upper()
            reason = str(coverage.get("scanStatus", {}).get("reason") or "").upper()
            if status == "ACTIVE":
                findings = _inspector_pages(
                    inspector2=inspector2,
                    operation_name="list_findings",
                    result_key="findings",
                    filter_criteria={
                        "resourceType": [
                            {
                                "comparison": "EQUALS",
                                "value": "AWS_ECR_CONTAINER_IMAGE",
                            }
                        ],
                        "ecrImageRepositoryName": [
                            {"comparison": "EQUALS", "value": repository_name}
                        ],
                        "ecrImageHash": [{"comparison": "EQUALS", "value": digest}],
                        "awsAccountId": [{"comparison": "EQUALS", "value": aws_account_id}],
                        "resourceId": [{"comparison": "EQUALS", "value": resource_id}],
                        "findingStatus": [{"comparison": "EQUALS", "value": "ACTIVE"}],
                    },
                )
                blocking = tuple(
                    finding
                    for finding in findings
                    if str(finding.get("severity") or "").upper() in _BLOCKING_INSPECTOR_SEVERITIES
                )
                if blocking:
                    raise RuntimeError(
                        "Inspector rejected the exact release image with "
                        f"{len(blocking)} active HIGH/CRITICAL finding(s)"
                    )
                return {
                    "schema_version": "1",
                    "provider": "amazon-inspector2",
                    # Compatibility status consumed by the portable release
                    # validator. The authoritative provider state is ACTIVE.
                    "imageScanStatus": {
                        "status": "COMPLETE",
                        "providerStatus": status,
                        "reason": reason,
                    },
                    "image": {
                        "repository": repository_name,
                        "digest": digest,
                        "resource_id": resource_id,
                        "aws_account_id": aws_account_id,
                    },
                    "coverage": coverage,
                    "active_findings": findings,
                    "active_finding_count": len(findings),
                    "blocking_finding_count": 0,
                }
            if reason not in _PENDING_INSPECTOR_REASONS:
                raise RuntimeError(
                    "Inspector image coverage failed closed "
                    f"with status {status or 'UNKNOWN'}: {reason or 'UNKNOWN'}"
                )
        sleep(5)
    raise RuntimeError("timed out waiting for exact-image Inspector coverage")


def _wait_for_signature(
    *,
    ecr: Any,
    repository_name: str,
    digest: str,
    profile_arn: str,
    timeout_seconds: int,
    sleep: Callable[[float], None],
) -> dict[str, Any]:
    deadline = time.monotonic() + timeout_seconds
    while time.monotonic() < deadline:
        response = ecr.describe_image_signing_status(
            repositoryName=repository_name,
            imageId={"imageDigest": digest},
        )
        statuses = [
            item
            for item in response.get("signingStatuses", ())
            if item.get("signingProfileArn") == profile_arn
        ]
        if len(statuses) == 1:
            status = str(statuses[0].get("status") or "").upper()
            if status == "COMPLETE":
                return response
            if status in _TERMINAL_SIGNING_FAILURES:
                reason = statuses[0].get("failureReason") or statuses[0].get("failureCode")
                raise RuntimeError(f"ECR managed image signing failed: {reason or status}")
        sleep(5)
    raise RuntimeError("timed out waiting for ECR managed image signing")


def _build_one(
    *,
    spec: RuntimeImageSpec,
    repository_uri: str,
    repository_arn: str,
    repository_name: str,
    source_revision: str,
    build_provenance: OciBuildProvenance,
    output_dir: Path,
    root: Path,
    ecr: Any,
    inspector_client: Any,
    inspector2_client: Any,
    signing_profile_arn: str,
    runner: CommandRunner,
    sleep: Callable[[float], None],
    timeout_seconds: int,
    prepare_image: ImagePreparation | None,
    scan_sbom: SbomScanner,
    workspace: ReleaseEvidenceWorkspace,
    build_argument_values: Mapping[str, str],
    build_secret_options: tuple[str, ...],
) -> PublishedImage:
    tag = f"{source_revision}-{build_provenance.build_ref[:12]}-{spec.name}"
    tagged_uri = f"{repository_uri}:{tag}"
    _ensure_tag_available(ecr=ecr, repository_name=repository_name, tag=tag)
    provenance_arguments = {
        "GIT_SHA": source_revision,
        "IMAGE_TAG": tag,
        "BUILD_REF": build_provenance.build_ref,
    }
    reserved_overrides = frozenset(build_argument_values) & frozenset(provenance_arguments)
    if reserved_overrides:
        raise RuntimeError(
            "caller-provided build arguments cannot override provenance values: "
            + ", ".join(sorted(reserved_overrides))
        )
    contextual_arguments = {**build_argument_values, **provenance_arguments}
    missing_arguments = tuple(
        argument
        for argument in spec.required_build_arguments
        if argument not in contextual_arguments
    )
    if missing_arguments:
        raise RuntimeError(
            f"image {spec.name!r} has no value for required build arguments: "
            + ", ".join(missing_arguments)
        )
    build_command = [
        "docker",
        "buildx",
        "build",
        "--load",
        "--progress=plain",
        "--pull",
        "--platform",
        spec.platform,
    ]
    for argument in spec.required_build_arguments:
        build_command.extend(("--build-arg", f"{argument}={contextual_arguments[argument]}"))
    build_command.extend(build_secret_options)
    build_command.extend(("-f", spec.dockerfile, "-t", tagged_uri, "."))
    context = prepare_image(spec) if prepare_image is not None else nullcontext()
    with context as preparation_evidence:
        _run(build_command, cwd=root, runner=runner)
    if preparation_evidence is not None and not isinstance(
        preparation_evidence, ImagePreparationEvidence
    ):
        raise RuntimeError(
            f"image {spec.name!r} preparation must return ImagePreparationEvidence or None"
        )
    _verify_local_image_labels(
        tagged_uri=tagged_uri,
        source_revision=source_revision,
        build_ref=build_provenance.build_ref,
        root=root,
        runner=runner,
    )
    scan_reference = tagged_uri

    with workspace.staged_file(f"containers/{spec.name}/sbom.cdx.json") as (staged_sbom, sbom_path):
        _run(
            (
                "inspector-sbomgen",
                "container",
                "--image",
                scan_reference,
                "-o",
                str(staged_sbom),
            ),
            cwd=root,
            runner=runner,
        )
    with workspace.staged_file(f"containers/{spec.name}/inspector-sbom-scan.json") as (
        staged_scan,
        inspector_path,
    ):
        _scan_prepared_sbom(
            scan_sbom=scan_sbom,
            sbom_path=sbom_path,
            output_path=staged_scan,
            client=inspector_client,
            preparation_evidence=preparation_evidence,
        )
    _run(("docker", "push", tagged_uri), cwd=root, runner=runner)
    digest = _resolve_digest(ecr=ecr, repository_name=repository_name, tag=tag)
    digest_uri = f"{repository_uri}@{digest}"

    image_path = workspace.write_json(
        f"containers/{spec.name}/image.json",
        {
            "schema_version": "1",
            "name": spec.name,
            "owner": spec.owner,
            "source_revision": source_revision,
            "platform": spec.platform,
            "required_build_arguments": list(spec.required_build_arguments),
            "repository": repository_name,
            "tag": tag,
            "digest": digest,
            "uri": digest_uri,
            "build_provenance": build_provenance.to_dict(),
        },
    )
    ecr_scan_path = workspace.write_json(
        f"containers/{spec.name}/ecr-scan.json",
        _wait_for_inspector_scan(
            inspector2=inspector2_client,
            repository_arn=repository_arn,
            repository_name=repository_name,
            digest=digest,
            timeout_seconds=timeout_seconds,
            sleep=sleep,
        ),
    )
    signature_path = workspace.write_json(
        f"containers/{spec.name}/signature.json",
        _wait_for_signature(
            ecr=ecr,
            repository_name=repository_name,
            digest=digest,
            profile_arn=signing_profile_arn,
            timeout_seconds=timeout_seconds,
            sleep=sleep,
        ),
    )
    return PublishedImage(
        name=spec.name,
        owner=spec.owner,
        repository=repository_name,
        tag=tag,
        digest=digest,
        uri=digest_uri,
        platform=spec.platform,
        image_evidence=_relative(image_path, root),
        sbom=_relative(sbom_path, root),
        inspector_scan=_relative(inspector_path, root),
        ecr_scan=_relative(ecr_scan_path, root),
        signature=_relative(signature_path, root),
    )


def build_release_images(
    *,
    source_revision: str,
    repository_name: str,
    signing_profile_arn: str,
    output_dir: Path,
    repository_root: Path,
    image_specs: tuple[RuntimeImageSpec, ...],
    ecr: Any | None = None,
    inspector_client: Any | None = None,
    inspector2_client: Any | None = None,
    runner: CommandRunner = subprocess.run,
    sleep: Callable[[float], None] = time.sleep,
    timeout_seconds: int = 900,
    build_identity: str | None = None,
    prepare_image: ImagePreparation | None = None,
    scan_sbom: SbomScanner,
    build_argument_values: Mapping[str, str] | None = None,
    build_secret_env: Mapping[str, str] | None = None,
) -> Path:
    """Publish every runtime once and emit a signed-digest deployment manifest.

    ``build_secret_env`` maps provider-neutral BuildKit secret IDs to host
    environment-variable names. The AWS adapter validates presence, passes only
    ``id`` and ``env`` metadata to Docker, and never reads or records values.
    """

    if not _GIT_REVISION.fullmatch(source_revision):
        raise RuntimeError("OCI publication requires an immutable 40-character Git revision")
    if not repository_name or not signing_profile_arn:
        raise RuntimeError("ECR repository and AWS Signer profile are required")
    build_identity = (
        build_identity
        or os.environ.get("CODEBUILD_BUILD_ARN")
        or os.environ.get("CODEBUILD_BUILD_ID")
    )
    if not build_identity:
        raise RuntimeError("OCI publication requires the current CodeBuild execution identity")
    resolved_build_arguments = dict(build_argument_values or {})
    declared_build_arguments = frozenset(resolved_build_arguments).union(
        *(spec.required_build_arguments for spec in image_specs)
    )
    build_secret_options = _buildkit_secret_env_options(
        build_secret_env or {},
        environment=os.environ,
        build_argument_names=declared_build_arguments,
    )
    repository_root = repository_root.resolve()
    output_dir = output_dir.resolve()
    if not output_dir.is_relative_to(repository_root):
        raise RuntimeError("OCI evidence output must remain inside the release bundle")
    workspace = ReleaseEvidenceWorkspace(output_dir)
    if ecr is None or inspector_client is None or inspector2_client is None:
        import boto3
        from botocore.config import Config

        config = Config(retries={"mode": "adaptive", "total_max_attempts": 8})
        session = boto3.Session(region_name=os.environ.get("AWS_REGION"))
        ecr = ecr or session.client("ecr", config=config)
        inspector_client = inspector_client or session.client("inspector-scan", config=config)
        inspector2_client = inspector2_client or session.client("inspector2", config=config)

    repositories = ecr.describe_repositories(repositoryNames=[repository_name]).get(
        "repositories", ()
    )
    if len(repositories) != 1:
        raise RuntimeError("release ECR repository could not be resolved")
    repository_uri = str(repositories[0].get("repositoryUri") or "")
    repository_arn = str(repositories[0].get("repositoryArn") or "")
    if not repository_uri or not repository_arn:
        raise RuntimeError("release ECR repository did not expose its URI and ARN")

    _verify_enhanced_scanning(ecr=ecr, repository_name=repository_name)
    _verify_managed_signing(
        ecr=ecr,
        repository_name=repository_name,
        profile_arn=signing_profile_arn,
    )
    _login_ecr(ecr=ecr, repository_uri=repository_uri, runner=runner, root=repository_root)
    images = tuple(
        _build_one(
            spec=spec,
            repository_uri=repository_uri,
            repository_arn=repository_arn,
            repository_name=repository_name,
            source_revision=source_revision,
            build_provenance=describe_build_inputs(
                repository_root=repository_root,
                dockerfile=spec.dockerfile,
                platform=spec.platform,
                source_revision=source_revision,
                build_identity=build_identity,
            ),
            output_dir=output_dir,
            root=repository_root,
            ecr=ecr,
            inspector_client=inspector_client,
            inspector2_client=inspector2_client,
            signing_profile_arn=signing_profile_arn,
            runner=runner,
            sleep=sleep,
            timeout_seconds=timeout_seconds,
            prepare_image=prepare_image,
            scan_sbom=scan_sbom,
            workspace=workspace,
            build_argument_values=resolved_build_arguments,
            build_secret_options=build_secret_options,
        )
        for spec in image_specs
    )
    manifest = workspace.write_json(
        "container-images.json",
        {
            "schema_version": "1",
            "source_revision": source_revision,
            "signing_profile_arn": signing_profile_arn,
            "images": [asdict(image) for image in images],
        },
    )
    return manifest


run_command = _run
verify_enhanced_scanning = _verify_enhanced_scanning
verify_managed_signing = _verify_managed_signing
wait_for_inspector_scan = _wait_for_inspector_scan
wait_for_signature = _wait_for_signature


__all__ = [
    "ImagePreparationEvidence",
    "PublishedImage",
    "RuntimeImageSpec",
    "build_release_images",
    "image_specs_from_requirements",
    "run_command",
    "verify_enhanced_scanning",
    "verify_managed_signing",
    "wait_for_inspector_scan",
    "wait_for_signature",
]
