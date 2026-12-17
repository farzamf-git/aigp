"""Declarative, workload-owned CI profiles."""

from __future__ import annotations

import hashlib
import json
from enum import StrEnum

from pydantic import Field, model_validator

from agentic_harness.shared.contracts import ImmutableSchema
from agentic_harness_delivery.ci.contracts.evidence import CheckEvidence
from agentic_harness_delivery.ci.execution.credentials import CredentialEnvironmentPolicy


class CIControl(StrEnum):
    """Portable control identifiers shared by agentic repositories."""

    LINT = "lint"
    FORMAT = "format"
    CONFIGURATION = "configuration"
    ARCHITECTURE = "architecture"
    GENERATED_ARTIFACTS = "generated_artifacts"
    CONTRACT_COMPATIBILITY = "contract_compatibility"
    TESTS = "tests"
    EVALUATION = "evaluation"
    SBOM = "sbom"
    VULNERABILITY_SCAN = "vulnerability_scan"
    SIGNING = "signing"
    PROVENANCE = "provenance"
    EVIDENCE_SCHEMA = "evidence_schema"
    EVIDENCE_REDACTION = "evidence_redaction"
    DEPENDENCY_DIRECTION = "dependency_direction"
    FULL_ADOPTION = "full_adoption"


class CredentialMode(StrEnum):
    """Maximum credentials a CI profile is allowed to consume."""

    NONE = "none"
    MANAGED_EVALUATION = "managed_evaluation"
    RELEASE = "release"


class CommandCheck(ImmutableSchema):
    """One workload-bound command implementing a reusable CI control."""

    check_id: str = Field(pattern=r"^[a-z][a-z0-9_.-]{1,127}$")
    control: CIControl
    description: str = Field(min_length=1, max_length=1024)
    command: tuple[str, ...] = Field(min_length=1)
    required: bool = True
    timeout_seconds: int = Field(default=900, ge=1, le=7200)
    credential_mode: CredentialMode | None = None


class CIProfile(ImmutableSchema):
    """Enforceable PR or release profile adopted by a workload."""

    profile_id: str = Field(pattern=r"^[a-z][a-z0-9_.@/-]{2,255}$")
    credential_mode: CredentialMode
    checks: tuple[CommandCheck, ...] = Field(min_length=1)
    required_controls: frozenset[CIControl] = Field(min_length=1)
    environment_policy: CredentialEnvironmentPolicy = CredentialEnvironmentPolicy()
    require_evaluation: bool = True
    require_content_addressed_artifacts: bool = True

    @model_validator(mode="after")
    def _validate_profile(self) -> CIProfile:
        check_ids = [check.check_id for check in self.checks]
        if len(check_ids) != len(set(check_ids)):
            raise ValueError("CI profile check_id values must be unique")
        implemented = {check.control for check in self.checks if check.required}
        missing = self.required_controls - implemented
        if missing:
            names = ", ".join(sorted(control.value for control in missing))
            raise ValueError(f"CI profile does not implement required controls: {names}")
        if self.require_evaluation and CIControl.EVALUATION not in implemented:
            raise ValueError("evaluation must be a required CI control")
        rank = {
            CredentialMode.NONE: 0,
            CredentialMode.MANAGED_EVALUATION: 1,
            CredentialMode.RELEASE: 2,
        }
        excessive = tuple(
            check.check_id
            for check in self.checks
            if check.credential_mode is not None
            and rank[check.credential_mode] > rank[self.credential_mode]
        )
        if excessive:
            raise ValueError(
                "CI checks exceed the profile credential ceiling: " + ", ".join(excessive)
            )
        return self

    def policy_digest(self) -> str:
        """Return a deterministic digest of the complete enforceable profile."""

        environment = self.environment_policy.model_dump(mode="json")
        payload = {
            "profile_id": self.profile_id,
            "credential_mode": self.credential_mode.value,
            "required_controls": sorted(control.value for control in self.required_controls),
            "environment_policy": {
                name: sorted(value) if isinstance(value, list) else value
                for name, value in sorted(environment.items())
            },
            "require_evaluation": self.require_evaluation,
            "require_content_addressed_artifacts": self.require_content_addressed_artifacts,
            "checks": [
                {
                    **check.model_dump(mode="json"),
                    "control": check.control.value,
                    "credential_mode": (
                        check.credential_mode.value if check.credential_mode is not None else None
                    ),
                }
                for check in self.checks
            ],
        }
        canonical = json.dumps(payload, sort_keys=True, separators=(",", ":"))
        return hashlib.sha256(canonical.encode("utf-8")).hexdigest()


class CIProfileResult(ImmutableSchema):
    """Complete local/CI execution evidence for a selected profile."""

    schema_version: str = Field(default="1", pattern=r"^1$")
    profile_id: str
    profile_digest: str = Field(pattern=r"^[0-9a-f]{64}$")
    declared_check_ids: tuple[str, ...] = Field(min_length=1)
    required_check_ids: frozenset[str] = Field(min_length=1)
    required_controls: frozenset[CIControl] = Field(min_length=1)
    passed: bool
    checks: tuple[CheckEvidence, ...]

    @model_validator(mode="after")
    def _validate_evidence(self) -> CIProfileResult:
        if len(self.declared_check_ids) != len(set(self.declared_check_ids)):
            raise ValueError("declared CI check identifiers must be unique")
        declared = set(self.declared_check_ids)
        if not self.required_check_ids <= declared:
            raise ValueError("required CI checks must be declared by the profile")
        check_ids = [check.check_id for check in self.checks]
        if len(check_ids) != len(set(check_ids)):
            raise ValueError("CI profile evidence contains duplicate checks")
        if not set(check_ids) <= declared:
            raise ValueError("CI profile evidence contains undeclared checks")
        evidence = {check.check_id: check for check in self.checks}
        calculated = all(
            check_id in evidence and evidence[check_id].passed
            for check_id in self.required_check_ids
        )
        if self.passed != calculated:
            raise ValueError("CI profile passed flag is inconsistent with required evidence")
        return self

    def require_profile(self, profile: CIProfile) -> None:
        """Fail unless persisted evidence exactly matches the expected policy."""

        if self.profile_id != profile.profile_id:
            raise ValueError("CI profile evidence has the wrong profile identifier")
        if self.profile_digest != profile.policy_digest():
            raise ValueError("CI profile evidence policy digest does not match")
        declared = tuple(check.check_id for check in profile.checks)
        required = frozenset(check.check_id for check in profile.checks if check.required)
        if self.declared_check_ids != declared or self.required_check_ids != required:
            raise ValueError("CI profile evidence check declaration does not match")
        if self.required_controls != profile.required_controls:
            raise ValueError("CI profile evidence required controls do not match")


__all__ = [
    "CIControl",
    "CIProfile",
    "CIProfileResult",
    "CommandCheck",
    "CredentialMode",
]
