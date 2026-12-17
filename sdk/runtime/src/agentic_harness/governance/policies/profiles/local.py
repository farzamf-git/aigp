"""Offline-first Cedar authoring profile."""

from __future__ import annotations

from collections.abc import Mapping
from pathlib import Path

from pydantic import ConfigDict, Field

from agentic_harness.governance.policies.contracts import CedarPolicySpec
from agentic_harness.governance.policies.validation import (
    CedarCliReport,
    validate_cedar_bundle_locally,
)
from agentic_harness.shared.contracts import ImmutableSchema


class LocalCedarProfile(ImmutableSchema):
    """A deterministic schema, policy, and decision-test bundle."""

    model_config = ConfigDict(populate_by_name=True)

    cedar_schema: str = Field(min_length=1, alias="schema")
    policies: tuple[CedarPolicySpec, ...] = Field(min_length=1)
    tests: tuple[Mapping[str, object], ...] = Field(min_length=1)

    def validate(self, cedar_binary: str | Path) -> CedarCliReport:
        """Run the official Cedar CLI before any cloud mutation."""

        return validate_cedar_bundle_locally(
            cedar_binary=cedar_binary,
            schema=self.cedar_schema,
            policies=self.policies,
            tests=self.tests,
        )
