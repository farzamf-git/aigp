"""Provider-neutral requirements for independently deployable images."""

from __future__ import annotations

import re

from pydantic import Field, model_validator

from agentic_harness.shared.contracts.schema import ImmutableSchema


class DeployableImageRequirement(ImmutableSchema):
    """One reusable capability's immutable image-build contribution."""

    name: str = Field(pattern=r"^[a-z0-9][a-z0-9-]{0,63}$")
    owner: str = Field(min_length=1, max_length=128)
    dockerfile: str = Field(min_length=1, max_length=512)
    platform: str = Field(pattern=r"^linux/(?:amd64|arm64)$")
    preparation_ref: str | None = Field(default=None, min_length=1, max_length=128)
    required_build_arguments: tuple[str, ...] = (
        "GIT_SHA",
        "IMAGE_TAG",
        "BUILD_REF",
    )

    @model_validator(mode="after")
    def _validate_portable_path(self) -> DeployableImageRequirement:
        if self.dockerfile.startswith("/") or ".." in self.dockerfile.split("/"):
            raise ValueError("image Dockerfile must be a repository-relative path")
        if not self.required_build_arguments:
            raise ValueError("at least one required image build argument is required")
        if len(self.required_build_arguments) != len(set(self.required_build_arguments)):
            raise ValueError("required image build arguments must be unique")
        invalid_arguments = tuple(
            argument
            for argument in self.required_build_arguments
            if not re.fullmatch(r"[A-Z_][A-Z0-9_]*", argument)
        )
        if invalid_arguments:
            raise ValueError(
                "required image build arguments must be portable environment names: "
                + ", ".join(invalid_arguments)
            )
        return self


__all__ = ["DeployableImageRequirement"]
