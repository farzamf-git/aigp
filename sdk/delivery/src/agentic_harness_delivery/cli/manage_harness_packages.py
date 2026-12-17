"""Publish, promote, and verify pre-certified AIGP package candidates."""

from __future__ import annotations

import argparse
import json
from pathlib import Path

from agentic_harness_delivery.cd.codeartifact import (
    PackageCandidateManifest,
    PackagePublicationPolicy,
    PackageRepositoryBinding,
    promote_candidate,
    publish_candidate,
    verify_release_candidate,
)

ROOT = Path.cwd().resolve()


def _policy(root: Path) -> PackagePublicationPolicy:
    return PackagePublicationPolicy.load(root)


def _binding(policy: PackagePublicationPolicy, path: Path | None) -> PackageRepositoryBinding:
    return PackageRepositoryBinding.load(path or policy.deployment_outputs_path)


def _candidate(policy: PackagePublicationPolicy, path: Path | None) -> PackageCandidateManifest:
    return PackageCandidateManifest.load(path or policy.candidate_manifest_path)


def _evidence_path(
    policy: PackagePublicationPolicy,
    *,
    operation: str,
    version: str,
    override: Path | None,
) -> Path:
    return override or policy.promotion_evidence_directory / f"{version}-{operation}.json"


def _publish(arguments, policy: PackagePublicationPolicy) -> int:
    candidate = _candidate(policy, arguments.candidate)
    path = _evidence_path(
        policy,
        operation="publish",
        version=candidate.release_version,
        override=arguments.evidence,
    )
    publish_candidate(
        ROOT,
        artifacts_directory=arguments.artifacts.resolve(),
        policy=policy,
        binding=_binding(policy, arguments.outputs),
        candidate=candidate,
        evidence_path=path,
    )
    print(path)
    return 0


def _promote(arguments, policy: PackagePublicationPolicy) -> int:
    candidate = _candidate(policy, arguments.candidate)
    path = _evidence_path(
        policy,
        operation="promote",
        version=candidate.release_version,
        override=arguments.evidence,
    )
    promote_candidate(
        policy=policy,
        binding=_binding(policy, arguments.outputs),
        candidate=candidate,
        evidence_path=path,
    )
    print(path)
    return 0


def _verify(arguments, policy: PackagePublicationPolicy) -> int:
    candidate = _candidate(policy, arguments.candidate)
    path = _evidence_path(
        policy,
        operation="verify",
        version=candidate.release_version,
        override=arguments.evidence,
    )
    verify_release_candidate(
        policy=policy,
        binding=_binding(policy, arguments.outputs),
        candidate=candidate,
        evidence_path=path,
    )
    print(path)
    return 0


def _status(arguments, policy: PackagePublicationPolicy) -> int:
    status = {
        "publication_enabled": policy.publication_enabled,
        "deployment_outputs_available": (
            arguments.outputs or policy.deployment_outputs_path
        ).is_file(),
        "candidate_manifest_available": (
            arguments.candidate or policy.candidate_manifest_path
        ).is_file(),
        "packages": policy.packages,
        "stack_name": policy.stack_name,
    }
    print(json.dumps(status, indent=2, sort_keys=True))
    return 0


def main() -> int:
    """Dispatch one package lifecycle operation."""

    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "--repository-root",
        type=Path,
        default=Path.cwd(),
        help="AIGP repository root containing blueprints/release",
    )
    subparsers = parser.add_subparsers(dest="operation", required=True)

    for operation in ("publish", "promote", "verify", "status"):
        command = subparsers.add_parser(operation)
        command.add_argument("--outputs", type=Path)
        command.add_argument("--candidate", type=Path)
        if operation != "status":
            command.add_argument("--evidence", type=Path)
        if operation == "publish":
            command.add_argument("--artifacts", type=Path, default=Path("build/release/packages"))

    arguments = parser.parse_args()
    global ROOT
    ROOT = arguments.repository_root.resolve()
    policy = _policy(ROOT)
    return {
        "publish": _publish,
        "promote": _promote,
        "verify": _verify,
        "status": _status,
    }[arguments.operation](arguments, policy)


if __name__ == "__main__":
    raise SystemExit(main())
