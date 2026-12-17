"""CD-owned configuration contracts."""

from __future__ import annotations

from pydantic import Field, model_validator

from agentic_harness.shared.config.base import ConfigModel
from agentic_harness_delivery.cd.contracts import VerificationContract, VerificationScope


class BaseCdConfig(ConfigModel):
    """Portable governed-promotion controls above deployment mechanics."""

    enabled: bool = True
    environment: str = Field(default="dev", pattern="^(dev|test|staging|prod)$")
    source_environment: str = "ci"
    target_template: str = "infra/cloudformation/delivery/workload-release.yaml"
    require_manual_approval: bool = True
    require_signed_release: bool = True
    require_exact_artifact_binding: bool = True
    require_certification_suite_binding: bool = True
    observation_seconds: int = Field(default=300, ge=0, le=86400)
    minimum_health_samples: int = Field(default=1, ge=1, le=100000)
    maximum_failed_health_samples: int = Field(default=0, ge=0, le=100000)
    verification_scope: VerificationScope = VerificationScope.FULL

    @model_validator(mode="after")
    def full_scope_requires_exact_binding(self) -> BaseCdConfig:
        """Reject a full-verification profile that weakens artifact binding."""

        if (
            self.verification_scope is VerificationScope.FULL
            and not self.require_exact_artifact_binding
        ):
            raise ValueError("full verification requires exact artifact binding")
        return self

    def resolve_verification_contract(
        self,
        override: VerificationScope | str | None = None,
    ) -> VerificationContract:
        """Resolve an optional adopter input through the reusable scope contract."""

        scope = self.verification_scope
        if override is not None:
            scope = (
                override
                if isinstance(override, VerificationScope)
                else VerificationScope.parse(override)
            )
        if scope is VerificationScope.FULL and not self.require_exact_artifact_binding:
            raise ValueError("full verification requires exact artifact binding")
        return VerificationContract.for_scope(scope)


__all__ = ["BaseCdConfig"]
