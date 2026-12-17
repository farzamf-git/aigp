"""Dogwood session-budget contracts composed with native Gateway rate limits."""

from __future__ import annotations

import re
from decimal import Decimal

from pydantic import Field, field_validator, model_validator

from agentic_harness.governance.policies.contracts.cedar import (
    PolicyEnforcementMode,
    PolicyValidationMode,
)
from agentic_harness.governance.policies.contracts.dogwood import DogwoodPolicySpec
from agentic_harness.shared.contracts import ImmutableSchema

_ACTION_PATTERN = re.compile(r"^[A-Za-z0-9][A-Za-z0-9_.:/-]{0,255}$")
_FIELD_PATTERN = re.compile(r"^[A-Za-z_][A-Za-z0-9_.]{0,127}$")
_WINDOW_PATTERN = re.compile(r"^([1-9][0-9]{0,3})([mh])$")


class DogwoodSessionBudget(ImmutableSchema):
    """Session-scoped count and cumulative-value controls.

    This is intentionally not a durable monetary ledger. ``agentic-finops``
    remains authoritative across policy sessions, days, workflows, and billing
    periods.
    """

    name: str = Field(min_length=1, max_length=40, pattern=r"^[A-Za-z][A-Za-z0-9_]*$")
    gateway_arn: str = Field(pattern=r"^arn:aws[a-zA-Z-]*:bedrock-agentcore:")
    action: str = Field(min_length=1, max_length=256)
    window: str = Field(default="1h", pattern=r"^[1-9][0-9]{0,3}[mh]$")
    max_requests: int | None = Field(default=None, ge=1)
    cumulative_input_field: str | None = Field(default=None, min_length=1, max_length=128)
    max_cumulative_value: Decimal | None = Field(default=None, gt=0)
    trusted_value_ref: str | None = Field(default=None, min_length=1, max_length=256)
    enforcement_mode: PolicyEnforcementMode = PolicyEnforcementMode.LOG_ONLY
    validation_mode: PolicyValidationMode = PolicyValidationMode.FAIL_ON_ANY_FINDINGS
    version: str = Field(default="v1", min_length=1, max_length=32)
    target_contract_refs: tuple[str, ...] = ()

    @field_validator("action")
    @classmethod
    def _safe_action(cls, value: str) -> str:
        if not _ACTION_PATTERN.fullmatch(value):
            raise ValueError("Dogwood budget action contains unsupported characters")
        return value

    @field_validator("cumulative_input_field")
    @classmethod
    def _safe_input_field(cls, value: str | None) -> str | None:
        if value is not None and not _FIELD_PATTERN.fullmatch(value):
            raise ValueError("Dogwood cumulative field must be a dotted identifier")
        return value

    @model_validator(mode="after")
    def _validate_budget(self) -> DogwoodSessionBudget:
        match = _WINDOW_PATTERN.fullmatch(self.window)
        assert match is not None
        amount, unit = int(match.group(1)), match.group(2)
        minutes = amount if unit == "m" else amount * 60
        if minutes > 1_440:
            raise ValueError("Dogwood session budget window must not exceed 24 hours")
        cumulative = (
            self.cumulative_input_field,
            self.max_cumulative_value,
            self.trusted_value_ref,
        )
        if any(value is not None for value in cumulative) and not all(
            value is not None for value in cumulative
        ):
            raise ValueError(
                "cumulative budgets require input field, maximum, and trusted producer reference"
            )
        if self.max_requests is None and self.max_cumulative_value is None:
            raise ValueError("a Dogwood session budget requires a count or cumulative limit")
        return self

    def policies(self) -> tuple[DogwoodPolicySpec, ...]:
        """Render independently deployable Dogwood policies.

        Independent policies make count and cumulative outcomes separately
        observable and avoid hiding the authoritative reason for a deny.
        """

        action = f'AgentCore::Action::"{self.action}"'
        response_scope = (
            "eventPrincipal: principal, eventResource: resource, sessionId: context.sessionId"
        )
        response_events = f"{action}::response{{{response_scope}}}"
        resource = f'AgentCore::Gateway::"{self.gateway_arn}"'
        common = f"forbid (principal, action == {action}, resource == {resource})"
        policies: list[DogwoodPolicySpec] = []
        if self.max_requests is not None:
            policies.append(
                self._policy(
                    suffix="Count",
                    statement=(
                        f"{common} when temporal {{ exists (n: Long). "
                        f"((count for (t: Timepoint). where (formerly within "
                        f"{self.window} ({response_events} && tp(t)))) == n "
                        f"&& n >= {self.max_requests}) }};"
                    ),
                    description=(
                        f"Session count ceiling for {self.action}: "
                        f"{self.max_requests} within {self.window}"
                    ),
                )
            )
        if self.max_cumulative_value is not None:
            maximum = format(self.max_cumulative_value, "f")
            field = self.cumulative_input_field
            value_events = f"{action}::response{{{response_scope}, input.{field}: a}}"
            policies.append(
                self._policy(
                    suffix="Value",
                    statement=(
                        f"{common} when temporal {{ exists (total: Long). "
                        f"((sum a for (a: Long), (t: Timepoint). where "
                        f"(formerly within {self.window} ({value_events} && tp(t)))) "
                        f"== total && total + context.input.{field} > {maximum}) }};"
                    ),
                    description=(
                        f"Session cumulative-value ceiling for {self.action}; trusted value "
                        f"producer {self.trusted_value_ref}"
                    ),
                )
            )
        return tuple(policies)

    def _policy(self, *, suffix: str, statement: str, description: str) -> DogwoodPolicySpec:
        return DogwoodPolicySpec(
            name=f"{self.name}{suffix}",
            statement=statement,
            description=description,
            enforcement_mode=self.enforcement_mode,
            validation_mode=self.validation_mode,
            version=self.version,
            target_contract_refs=self.target_contract_refs,
            action_refs=(self.action,),
        )
