"""``GatewayPolicySet`` v1: the hub or spoke AgentCore Policy rules paired with one bundle (CTL-5).

Schema and native limits only. Control publishes the set as a signed file of
its bundle; the shared Gateway's policy engine is the authority
(``validationMode=FAIL_ON_ANY_FINDINGS``) and forbid wins there. The limits
below are the AgentCore Policy quotas (none adjustable), checked before any
AWS call so publish refuses a set the engine would refuse.
"""

from __future__ import annotations

import re
from collections.abc import Iterable
from enum import StrEnum
from typing import Literal

from pydantic import Field, model_validator

from agentic_harness.shared.contracts import ImmutableSchema

GATEWAY_POLICY_SET_SCHEMA = "aigp.gateway-policy-set.v1"
MAX_POLICY_BYTES = 10 * 1024
MAX_ENGINE_POLICY_BYTES = 200 * 1024
MAX_TEMPORAL_POLICIES_PER_ENGINE = 20
MAX_TEMPORAL_OPERATORS_PER_POLICY = 3
MAX_TEMPORAL_WINDOW_SECONDS = 24 * 3600
# Every Dogwood temporal operator (formerly, since, count, sum) takes one ``within <window>``.
_WINDOW = re.compile(r"\bwithin\s+((?:\d+[dhms])+)\b")
_UNIT_SECONDS = {"d": 86_400, "h": 3_600, "m": 60, "s": 1}


class PolicyLanguage(StrEnum):
    CEDAR = "cedar"
    DOGWOOD = "dogwood"


class GatewayPolicy(ImmutableSchema):
    """One policy on the shared Gateway engine; new or changed rules start LOG_ONLY."""

    name: str = Field(min_length=1, max_length=48, pattern=r"^[A-Za-z][A-Za-z0-9_]*$")
    language: PolicyLanguage
    statement: str = Field(min_length=35, max_length=10_000)
    enforcement_mode: Literal["LOG_ONLY", "ACTIVE"] = "LOG_ONLY"
    # The bundle head version whose LOG_ONLY decisions were reviewed before ACTIVE (race fix P3).
    shadow_tested_version: int | None = Field(default=None, ge=1)

    @model_validator(mode="after")
    def _check(self) -> GatewayPolicy:
        if len(self.statement.encode()) > MAX_POLICY_BYTES:
            raise ValueError(f"policy {self.name} exceeds the {MAX_POLICY_BYTES}-byte AgentCore Policy limit")
        windows = self.temporal_windows
        if windows and self.language is not PolicyLanguage.DOGWOOD:
            raise ValueError(f"policy {self.name} uses temporal operators; declare it as Dogwood")
        if len(windows) > MAX_TEMPORAL_OPERATORS_PER_POLICY:
            raise ValueError(f"policy {self.name} has {len(windows)} temporal operators; the limit is 3")
        if any(seconds > MAX_TEMPORAL_WINDOW_SECONDS for seconds in windows):
            raise ValueError(f"policy {self.name} looks back more than 24 h")
        if (self.enforcement_mode == "ACTIVE") != (self.shadow_tested_version is not None):
            raise ValueError("an ACTIVE policy names the bundle version it was shadow-tested at, LOG_ONLY none")
        return self

    @property
    def temporal_windows(self) -> tuple[int, ...]:
        # shortcut: lexical scan of ``within <n><unit>``; the native validator stays the authority.
        return tuple(
            sum(int(amount) * _UNIT_SECONDS[unit] for amount, unit in re.findall(r"(\d+)([dhms])", window))
            for window in _WINDOW.findall(self.statement)
        )

    @property
    def is_temporal(self) -> bool:
        return bool(self.temporal_windows)


class GatewayPolicySet(ImmutableSchema):
    """The policies one scope (hub or spoke) owns on the shared engine, bound to its bundle."""

    schema_version: Literal["aigp.gateway-policy-set.v1"] = GATEWAY_POLICY_SET_SCHEMA
    bundle_ref: str = Field(min_length=1, max_length=512)
    bundle_digest: str = Field(pattern=r"^sha256:[0-9a-f]{64}$")
    policies: tuple[GatewayPolicy, ...] = ()

    @model_validator(mode="after")
    def _check(self) -> GatewayPolicySet:
        names = [policy.name for policy in self.policies]
        if len(names) != len(set(names)):
            raise ValueError("policy names must be unique")
        check_engine_limits(self.policies)
        return self


def check_engine_limits(policies: Iterable[GatewayPolicy]) -> None:
    """Refuse a combined engine set over the per-engine quotas (all scopes share one engine)."""

    policies = tuple(policies)
    temporal = sum(policy.is_temporal for policy in policies)
    if temporal > MAX_TEMPORAL_POLICIES_PER_ENGINE:
        raise ValueError(f"{temporal} temporal policies on one engine; the limit is {MAX_TEMPORAL_POLICIES_PER_ENGINE}")
    total = sum(len(policy.statement.encode()) for policy in policies)
    if total > MAX_ENGINE_POLICY_BYTES:
        raise ValueError(f"{total} policy bytes on one engine; the limit is {MAX_ENGINE_POLICY_BYTES}")


__all__ = [
    "GATEWAY_POLICY_SET_SCHEMA",
    "MAX_ENGINE_POLICY_BYTES",
    "MAX_POLICY_BYTES",
    "MAX_TEMPORAL_OPERATORS_PER_POLICY",
    "MAX_TEMPORAL_POLICIES_PER_ENGINE",
    "MAX_TEMPORAL_WINDOW_SECONDS",
    "GatewayPolicy",
    "GatewayPolicySet",
    "PolicyLanguage",
    "check_engine_limits",
]
