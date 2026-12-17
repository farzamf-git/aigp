"""CodeBuild pipeline documentation and introspection.

The default AgentCore deploy path builds the container image in AWS CodeBuild
rather than locally, which is otherwise opaque. This module makes the ordered
CI/CD phases explicit and lets a caller introspect a live or past build
(phase status, timing, and failure context) via the CodeBuild API.

- ``canonical_build_steps()`` — the canonical ordered phase list (no AWS calls),
  matching CodeBuild ``phaseType`` values so live reports line up 1:1.
- ``fetch_build_phases(build_id, region)`` — pull a real build's phases + timings
  + failure context.
- ``build_phase_report(build_id, region)`` — print a phase-by-phase report and
  return whether the build succeeded.

An application may supply its own ordered step list (with project-specific
narration) to ``print_build_pipeline``; the canonical set is a sensible default
for an AgentCore container deploy.
"""

from __future__ import annotations

from dataclasses import dataclass

from agentic_harness.shared.config import AwsEnvironment, as_region
from agentic_harness_delivery.deployment.console import StepError, hr, ok, step, warn


@dataclass(frozen=True)
class BuildStep:
    """One CI/CD build phase: what it does and why."""

    phase: str
    what: str


# Ordered phases a CodeBuild run executes for an AgentCore container deploy.
# Names match CodeBuild phaseType values so a live report lines up 1:1.
_CANONICAL_BUILD_STEPS: list[BuildStep] = [
    BuildStep("QUEUED", "build request accepted, waiting for a build host"),
    BuildStep("PROVISIONING", "provision the ARM64 build container"),
    BuildStep("DOWNLOAD_SOURCE", "download the source zip uploaded to S3"),
    BuildStep("INSTALL", "install the build image toolchain"),
    BuildStep("PRE_BUILD", "authenticate to ECR (get-login-password | docker login)"),
    BuildStep("BUILD", "docker build --platform linux/arm64 from the Dockerfile"),
    BuildStep("POST_BUILD", "docker push the versioned image tag to ECR"),
    BuildStep("UPLOAD_ARTIFACTS", "upload any build artifacts/reports"),
    BuildStep("FINALIZING", "finalize the build host"),
    BuildStep("COMPLETED", "build finished; the runtime launch proceeds"),
]


def canonical_build_steps() -> list[BuildStep]:
    """Return the canonical ordered CI/CD build phases (no AWS calls)."""
    return list(_CANONICAL_BUILD_STEPS)


def print_build_pipeline(steps: list[BuildStep] | None = None) -> None:
    """Print the CI/CD build pipeline as documentation (defaults to canonical)."""
    steps = steps or _CANONICAL_BUILD_STEPS
    step(
        "CodeBuild pipeline",
        "the ordered phases the cloud image build runs on the default deploy path",
    )
    for i, s in enumerate(steps, 1):
        ok(f"{i:>2}. {s.phase:<16} {s.what}")


def fetch_build_phases(
    build_id: str, region: str | AwsEnvironment, *, client_factory=None
) -> list[dict]:
    """Return a live/past build's phases with status + duration + failure context.

    ``region`` may be a region string or an :class:`AwsEnvironment`.
    """
    from botocore.exceptions import BotoCoreError, ClientError

    region = as_region(region)
    if client_factory is not None:
        client = client_factory(region)
    else:
        import boto3

        client = boto3.client("codebuild", region_name=region)
    try:
        resp = client.batch_get_builds(ids=[build_id])
    except (ClientError, BotoCoreError) as e:
        raise StepError(
            f"could not read build {build_id}: {e}", "check the build id + region"
        ) from e
    builds = resp.get("builds", [])
    if not builds:
        raise StepError(f"build {build_id} not found", "verify the build id")
    phases = []
    for ph in builds[0].get("phases", []):
        contexts = ph.get("contexts") or []
        phases.append(
            {
                "phase": ph.get("phaseType"),
                "status": ph.get("phaseStatus"),
                "duration_s": ph.get("durationInSeconds"),
                "message": "; ".join(
                    c.get("message", "").strip() for c in contexts if c.get("message")
                ),
            }
        )
    return phases


def build_phase_report(build_id: str, region: str | AwsEnvironment, *, client_factory=None) -> bool:
    """Print a build's phase-by-phase report; return True if it succeeded.

    ``region`` may be a region string or an :class:`AwsEnvironment`.
    """
    step(f"CodeBuild report: {build_id}", "show each phase's status, timing, and any failure")
    phases = fetch_build_phases(build_id, region, client_factory=client_factory)
    failed = False
    for ph in phases:
        line = f"{ph['phase']:<16} {ph['status'] or '-':<12} {ph['duration_s'] or 0:>4}s"
        if ph["status"] == "FAILED":
            failed = True
            warn(f"{line}  {ph['message'][:200]}")
        else:
            ok(line)
    print(hr())
    return not failed
