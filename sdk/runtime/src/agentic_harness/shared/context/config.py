"""Portable configuration for governed context compilation."""

from __future__ import annotations

from pydantic import Field, model_validator

from agentic_harness.shared.config.base import ConfigModel
from agentic_harness.shared.context.contracts import ContextTacticSpec
from agentic_harness.shared.context.sources import ContextSourceDefinition


class ContextStrategyConfig(ConfigModel):
    """Application-owned selection of one reusable compilation strategy."""

    version: str = Field(default="v1", min_length=1, max_length=64)
    profile: str = Field(min_length=1, max_length=64)
    tactics: tuple[ContextTacticSpec, ...] = Field(default_factory=tuple)
    max_serialized_bytes: int | None = Field(default=None, ge=1, le=10_000_000)
    max_estimated_tokens: int | None = Field(default=None, ge=1, le=2_000_000)
    max_fragments: int | None = Field(default=None, ge=1, le=10_000)

    @model_validator(mode="after")
    def validate_strategy(self) -> ContextStrategyConfig:
        """Reject unknown profiles and duplicate tactic declarations."""

        from agentic_harness.shared.context.profiles import profile_tactics

        profile_tactics(self.profile)
        names = [tactic.name for tactic in self.tactics]
        if len(names) != len(set(names)):
            raise ValueError("context strategy contains duplicate tactic names")
        return self

    def resolved_tactics(self) -> tuple[ContextTacticSpec, ...]:
        """Return explicit application tactics or the selected profile defaults."""

        if self.tactics:
            return self.tactics
        from agentic_harness.shared.context.profiles import profile_tactics

        return profile_tactics(self.profile)


class BaseContextCompilationConfig(ConfigModel):
    """Safe library defaults inherited and specialized by applications."""

    enabled: bool = True
    fail_closed: bool = True
    require_authorization: bool = True
    emit_evidence: bool = True
    default_profile: str = Field(default="exact-secure", min_length=1, max_length=64)
    max_serialized_bytes: int = Field(default=128_000, ge=1, le=10_000_000)
    max_estimated_tokens: int = Field(default=24_000, ge=1, le=2_000_000)
    max_fragments: int = Field(default=256, ge=1, le=10_000)


class BaseContextConnectivityConfig(ConfigModel):
    """Safe source-connectivity defaults specialized by consuming applications."""

    enabled: bool = True
    fail_closed: bool = True
    require_authorization: bool = True
    emit_evidence: bool = True
    sources: dict[str, ContextSourceDefinition] = Field(default_factory=dict)

    @model_validator(mode="after")
    def validate_source_keys(self) -> BaseContextConnectivityConfig:
        for source_id, definition in self.sources.items():
            if source_id != definition.source_id:
                raise ValueError(
                    f"context source key {source_id!r} must match source_id "
                    f"{definition.source_id!r}"
                )
        return self


__all__ = [
    "BaseContextCompilationConfig",
    "BaseContextConnectivityConfig",
    "ContextStrategyConfig",
]
