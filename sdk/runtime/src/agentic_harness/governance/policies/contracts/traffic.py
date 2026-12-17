"""Immutable native AgentCore Gateway traffic-governance contracts."""

from __future__ import annotations

import re
from enum import StrEnum

from pydantic import Field, field_validator, model_validator

from agentic_harness.shared.contracts import ImmutableSchema

_DIMENSION_PATTERN = re.compile(
    r"^(targetName|toolName|qualifiedModelId|\$\.context\.iam\.(principal|sourceIdentity)|"
    r"\$\.context\.jwt\.[A-Za-z_][A-Za-z0-9_.-]{0,61}[A-Za-z0-9_])$"
)


class RatePeriod(StrEnum):
    """Native AgentCore rate period."""

    SECOND = "second"
    MINUTE = "minute"


class Rate(ImmutableSchema):
    """One native request, token, or connection rate."""

    rate: float = Field(ge=0, le=10_000_000)
    period: RatePeriod = RatePeriod.MINUTE

    def as_sdk(self) -> dict:
        """Render the native AgentCore SDK shape."""

        return {"rate": self.rate, "period": self.period.value}


class GatewayRateLimitEntry(ImmutableSchema):
    """One matching entry within a native Gateway rate limit."""

    dimensions: dict[str, str] = Field(min_length=1, max_length=10)
    requests: Rate | None = None
    tokens: Rate | None = None
    connections: Rate | None = None

    @field_validator("dimensions")
    @classmethod
    def _validate_dimensions(cls, value: dict[str, str]) -> dict[str, str]:
        for key, dimension_value in value.items():
            if not _DIMENSION_PATTERN.fullmatch(key):
                raise ValueError(f"unsupported AgentCore rate-limit dimension: {key}")
            if not 1 <= len(dimension_value) <= 256:
                raise ValueError("rate-limit dimension values must be 1-256 characters")
        return value

    @model_validator(mode="after")
    def _require_a_limit(self) -> GatewayRateLimitEntry:
        if self.requests is None and self.tokens is None and self.connections is None:
            raise ValueError("a rate-limit entry requires requests, tokens, or connections")
        return self

    def as_sdk(self) -> dict:
        """Render the native AgentCore SDK shape."""

        value: dict = {"dimensions": dict(self.dimensions)}
        for key in ("requests", "tokens", "connections"):
            rate = getattr(self, key)
            if rate is not None:
                value[key] = [rate.as_sdk()]
        return value


class GatewayRateLimitPolicy(ImmutableSchema):
    """One independently evaluated native Gateway rate-limit resource."""

    rate_limit_id: str = Field(
        min_length=2,
        max_length=64,
        pattern=r"^[A-Za-z0-9][A-Za-z0-9_.-]{0,62}[A-Za-z0-9]$",
    )
    description: str = Field(default="", max_length=512)
    dimension_keys: tuple[str, ...] = Field(min_length=1, max_length=10)
    entries: tuple[GatewayRateLimitEntry, ...] = Field(min_length=1, max_length=1000)
    version: str = Field(default="v1", min_length=1, max_length=32)
    target_contract_refs: tuple[str, ...] = ()

    @field_validator("dimension_keys")
    @classmethod
    def _validate_dimension_keys(cls, value: tuple[str, ...]) -> tuple[str, ...]:
        if len(set(value)) != len(value):
            raise ValueError("rate-limit dimension keys must be unique")
        for key in value:
            if not _DIMENSION_PATTERN.fullmatch(key):
                raise ValueError(f"unsupported AgentCore rate-limit dimension: {key}")
        return value

    @model_validator(mode="after")
    def _entry_keys_match(self) -> GatewayRateLimitPolicy:
        expected = set(self.dimension_keys)
        for entry in self.entries:
            if set(entry.dimensions) != expected:
                raise ValueError("every entry must provide exactly the declared dimension keys")
            wildcard_seen = False
            for key in self.dimension_keys:
                value = entry.dimensions[key]
                if wildcard_seen and value != "*":
                    raise ValueError(
                        "rate-limit wildcard values may only occupy trailing "
                        "dimension-key positions"
                    )
                wildcard_seen = wildcard_seen or value == "*"
        return self

    @property
    def ref(self) -> str:
        """Stable, versioned rate-limit reference."""

        return f"gateway-rate-limit:{self.rate_limit_id}@{self.version}"

    def as_batch_entry(self) -> dict:
        """Render one BatchPutGatewayRateLimits entry."""

        value = {
            "rateLimitId": self.rate_limit_id,
            "dimensionKeys": list(self.dimension_keys),
            "entries": [entry.as_sdk() for entry in self.entries],
        }
        if self.description:
            value["description"] = self.description
        return value
