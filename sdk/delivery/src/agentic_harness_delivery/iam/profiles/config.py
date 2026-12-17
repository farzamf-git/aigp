"""Configuration profiles for IAM planning and application."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum


class IamProfileName(StrEnum):
    """Named reusable IAM profiles."""

    LOCAL = "local"
    STANDARD = "standard"
    PRODUCTION = "production"


@dataclass(frozen=True, slots=True)
class IamProfile:
    """IAM validation and convergence controls."""

    name: IamProfileName = IamProfileName.STANDARD
    validate_before_apply: bool = True
    fail_on_warnings: bool = False
    validate_with_access_analyzer: bool = False
    access_analyzer_blocking_types: tuple[str, ...] = ("ERROR",)
    simulate_before_apply: bool = False
    simulate_after_apply: bool = False
    allow_catalog_deletes: bool = False
    require_source_account_trust: bool = True
    allow_mutation: bool = True

    @classmethod
    def local(cls) -> IamProfile:
        """Return a no-AWS planning profile."""

        return cls(
            name=IamProfileName.LOCAL,
            simulate_after_apply=False,
            allow_mutation=False,
        )

    @classmethod
    def standard(cls) -> IamProfile:
        """Return the reusable secure default."""

        return cls()

    @classmethod
    def production(cls) -> IamProfile:
        """Return the strongest deployment profile."""

        return cls(
            name=IamProfileName.PRODUCTION,
            validate_before_apply=True,
            fail_on_warnings=True,
            validate_with_access_analyzer=True,
            access_analyzer_blocking_types=("ERROR", "SECURITY_WARNING"),
            simulate_before_apply=True,
            simulate_after_apply=True,
            allow_catalog_deletes=False,
            require_source_account_trust=True,
        )
