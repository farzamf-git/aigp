"""Local admission gate for registration manifests."""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass

from agentic_harness.control_plane.registry.registration.manifests import RegistrationManifest
from agentic_harness.control_plane.registry.registration.profiles import (
    ProtocolMinimumProfile,
    RegistrationProfile,
)

ManifestValidator = Callable[[RegistrationManifest], tuple[tuple[str, str], ...]]


@dataclass(frozen=True)
class AdmissionViolation:
    """One stable registration admission failure."""

    code: str
    field: str


@dataclass(frozen=True)
class AdmissionReport:
    """Complete local admission result."""

    profile: str
    violations: tuple[AdmissionViolation, ...] = ()

    @property
    def accepted(self) -> bool:
        return not self.violations


class RegistryAdmissionError(ValueError):
    """Raised when a manifest fails its selected registration profile."""

    def __init__(self, report: AdmissionReport) -> None:
        self.report = report
        summary = ", ".join(
            f"{violation.code}:{violation.field}" for violation in report.violations
        )
        super().__init__(f"registry admission failed ({report.profile}): {summary}")


class RegistryAdmission:
    """Compose profile minimums with host-injected validators."""

    def __init__(
        self,
        profile: RegistrationProfile = ProtocolMinimumProfile,
        *,
        validators: tuple[ManifestValidator, ...] = (),
    ) -> None:
        self._profile = profile
        self._validators = validators

    def inspect(self, manifest: RegistrationManifest) -> AdmissionReport:
        violations = [
            AdmissionViolation(code=code, field=field)
            for code, field in self._profile.violations(manifest)
        ]
        for validator in self._validators:
            violations.extend(
                AdmissionViolation(code=code, field=field) for code, field in validator(manifest)
            )
        return AdmissionReport(
            profile=self._profile.name,
            violations=tuple(violations),
        )

    def require(self, manifest: RegistrationManifest) -> RegistrationManifest:
        report = self.inspect(manifest)
        if not report.accepted:
            raise RegistryAdmissionError(report)
        return manifest


__all__ = [
    "AdmissionReport",
    "AdmissionViolation",
    "ManifestValidator",
    "RegistryAdmission",
    "RegistryAdmissionError",
]
