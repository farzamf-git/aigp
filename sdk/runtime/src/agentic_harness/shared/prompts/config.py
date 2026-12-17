"""Owner-local configuration for the Prompt capability."""

from __future__ import annotations

from pydantic import Field, model_validator

from agentic_harness.shared.config.base import ConfigModel


class BasePromptGovernanceConfig(ConfigModel):
    """Portable prompt-store and deterministic quality-policy settings.

    This is the canonical owner-local model migrated from
    ``agentic_harness.shared.config.features``. The old Config capability export remains a
    compatibility surface until consumers migrate.
    """

    backend: str = Field(default="local", pattern="^(local|s3)$")
    bucket: str | None = None
    prefix: str = "prompts"
    quality_enabled: bool = True
    max_total_tokens: int = Field(default=2_000, ge=1)
    max_section_tokens: int = Field(default=1_500, ge=1)
    max_negative_directives: int = Field(default=12, ge=0)
    max_repeated_instructions: int = Field(default=0, ge=0)
    max_conflicting_instructions: int = Field(default=0, ge=0)

    @model_validator(mode="after")
    def validate_prompt_backend(self) -> BasePromptGovernanceConfig:
        """Require a bucket whenever the S3 provider is selected."""

        if self.backend == "s3" and not self.bucket:
            raise ValueError("prompt bucket is required when backend is s3")
        return self


PromptConfig = BasePromptGovernanceConfig

__all__ = ["BasePromptGovernanceConfig", "PromptConfig"]
