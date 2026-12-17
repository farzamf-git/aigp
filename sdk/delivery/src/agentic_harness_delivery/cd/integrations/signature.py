"""Cryptographic verification adapter for detached AWS Signer envelopes."""

from __future__ import annotations

import hashlib
import json
import os
import subprocess
import tempfile
from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass
from pathlib import Path
from typing import Protocol


class DetachedSignatureVerifier(Protocol):
    """Verify a detached Notary envelope against payload and AWS trust identity."""

    def verify(
        self,
        *,
        payload: bytes,
        signature_envelope: bytes,
        trusted_identity: str,
        signing_job_ref: str,
        profile_version_arn: str,
    ) -> None:
        """Raise when cryptographic, trust, or revocation verification fails."""


CommandRunner = Callable[..., subprocess.CompletedProcess[str]]


def _sha256(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as stream:
        for block in iter(lambda: stream.read(1024 * 1024), b""):
            digest.update(block)
    return digest.hexdigest()


def _verified_executable(path: Path, expected_sha256: str, *, label: str) -> Path:
    resolved = path.resolve()
    if (
        not resolved.is_file()
        or len(expected_sha256) != 64
        or any(character not in "0123456789abcdef" for character in expected_sha256)
        or _sha256(resolved) != expected_sha256
    ):
        raise RuntimeError(f"{label} is missing or does not match its pinned checksum")
    return resolved


@dataclass(frozen=True)
class NotationGoDetachedVerifier:
    """Invoke a pinned notation-go verifier with the pinned AWS Signer plugin.

    The command is a deliberately small deployment adapter around notation-go.
    It must invoke the AWS Signer Notation plugin for trust and revocation
    verification and emit the JSON result contract validated below.
    """

    verifier_path: Path
    verifier_sha256: str
    aws_signer_plugin_path: Path
    aws_signer_plugin_sha256: str
    trust_policy_path: Path
    trust_policy_sha256: str
    runner: CommandRunner = subprocess.run

    def verify(
        self,
        *,
        payload: bytes,
        signature_envelope: bytes,
        trusted_identity: str,
        signing_job_ref: str,
        profile_version_arn: str,
    ) -> None:
        verifier = _verified_executable(
            self.verifier_path,
            self.verifier_sha256,
            label="notation-go detached verifier",
        )
        plugin = _verified_executable(
            self.aws_signer_plugin_path,
            self.aws_signer_plugin_sha256,
            label="AWS Signer Notation plugin",
        )
        trust_policy = _verified_executable(
            self.trust_policy_path,
            self.trust_policy_sha256,
            label="Notation trust policy",
        )

        with tempfile.TemporaryDirectory(prefix="agentic-cd-signature-") as directory:
            root = Path(directory)
            payload_path = root / "payload.json"
            signature_path = root / "signature-envelope.bin"
            payload_path.write_bytes(payload)
            signature_path.write_bytes(signature_envelope)
            command: Sequence[str] = (
                str(verifier),
                "verify",
                "--payload",
                str(payload_path),
                "--signature-envelope",
                str(signature_path),
                "--aws-signer-plugin",
                str(plugin),
                "--trust-policy",
                str(trust_policy),
                "--trusted-identity",
                trusted_identity,
                "--signing-job-ref",
                signing_job_ref,
                "--profile-version-arn",
                profile_version_arn,
                "--output",
                "json",
            )
            result = self.runner(
                command,
                check=False,
                capture_output=True,
                text=True,
                timeout=60,
            )
        if result.returncode != 0:
            raise RuntimeError("detached AWS Signer cryptographic verification failed")
        try:
            evidence = json.loads(result.stdout)
        except (json.JSONDecodeError, TypeError) as exc:
            raise RuntimeError("detached signature verifier returned invalid evidence") from exc
        expected = {
            "payload_sha256": hashlib.sha256(payload).hexdigest(),
            "signature_sha256": hashlib.sha256(signature_envelope).hexdigest(),
            "trusted_identity": trusted_identity,
            "signing_job_ref": signing_job_ref,
            "profile_version_arn": profile_version_arn,
        }
        if (
            not isinstance(evidence, Mapping)
            or evidence.get("verified") is not True
            or str(evidence.get("revocation_status") or "").upper() != "VALID"
            or any(evidence.get(key) != value for key, value in expected.items())
        ):
            raise RuntimeError(
                "detached signature verifier did not prove cryptographic trust and revocation"
            )


def detached_signature_verifier_from_environment(
    *,
    required: bool,
) -> DetachedSignatureVerifier | None:
    """Build the pinned command adapter from deployment-only environment inputs."""

    names = {
        "verifier_path": "CD_NOTATION_GO_VERIFIER",
        "verifier_sha256": "CD_NOTATION_GO_VERIFIER_SHA256",
        "aws_signer_plugin_path": "CD_AWS_SIGNER_NOTATION_PLUGIN",
        "aws_signer_plugin_sha256": "CD_AWS_SIGNER_NOTATION_PLUGIN_SHA256",
        "trust_policy_path": "CD_NOTATION_TRUST_POLICY",
        "trust_policy_sha256": "CD_NOTATION_TRUST_POLICY_SHA256",
    }
    values = {field: os.environ.get(name, "") for field, name in names.items()}
    missing = sorted(names[field] for field, value in values.items() if not value)
    if missing:
        if required:
            raise RuntimeError(
                "live detached signature verification is required but missing: "
                + ", ".join(missing)
            )
        return None
    return NotationGoDetachedVerifier(
        verifier_path=Path(values["verifier_path"]),
        verifier_sha256=values["verifier_sha256"],
        aws_signer_plugin_path=Path(values["aws_signer_plugin_path"]),
        aws_signer_plugin_sha256=values["aws_signer_plugin_sha256"],
        trust_policy_path=Path(values["trust_policy_path"]),
        trust_policy_sha256=values["trust_policy_sha256"],
    )


__all__ = [
    "DetachedSignatureVerifier",
    "NotationGoDetachedVerifier",
    "detached_signature_verifier_from_environment",
]
