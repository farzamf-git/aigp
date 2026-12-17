"""Config capability bridge without importing an application settings model."""

from __future__ import annotations

from collections.abc import Mapping
from typing import Any

from agentic_harness_delivery.iam.profiles import IamProfile, IamProfileName


def profile_from_mapping(values: Mapping[str, Any]) -> IamProfile:
    """Build an IAM profile from a bounded mapping supplied by the Config capability."""

    name = IamProfileName(str(values.get("name", IamProfileName.STANDARD)))
    defaults = {
        IamProfileName.LOCAL: IamProfile.local(),
        IamProfileName.STANDARD: IamProfile.standard(),
        IamProfileName.PRODUCTION: IamProfile.production(),
    }[name]
    return IamProfile(
        name=name,
        validate_before_apply=bool(
            values.get("validate_before_apply", defaults.validate_before_apply)
        ),
        fail_on_warnings=bool(values.get("fail_on_warnings", defaults.fail_on_warnings)),
        validate_with_access_analyzer=bool(
            values.get(
                "validate_with_access_analyzer",
                defaults.validate_with_access_analyzer,
            )
        ),
        access_analyzer_blocking_types=tuple(
            str(item)
            for item in values.get(
                "access_analyzer_blocking_types",
                defaults.access_analyzer_blocking_types,
            )
        ),
        simulate_before_apply=bool(
            values.get("simulate_before_apply", defaults.simulate_before_apply)
        ),
        simulate_after_apply=bool(
            values.get("simulate_after_apply", defaults.simulate_after_apply)
        ),
        allow_catalog_deletes=bool(
            values.get("allow_catalog_deletes", defaults.allow_catalog_deletes)
        ),
        require_source_account_trust=bool(
            values.get(
                "require_source_account_trust",
                defaults.require_source_account_trust,
            )
        ),
        allow_mutation=bool(values.get("allow_mutation", defaults.allow_mutation)),
    )
