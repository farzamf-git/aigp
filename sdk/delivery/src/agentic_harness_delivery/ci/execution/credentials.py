"""Explicit environment and credential isolation for profile execution."""

from __future__ import annotations

import os
from collections.abc import Mapping

from pydantic import Field, model_validator

from agentic_harness.shared.contracts import ImmutableSchema

_ENVIRONMENT_NAME = r"^[A-Z_][A-Z0-9_]{0,127}$"
_DEFAULT_PROCESS_ENVIRONMENT = frozenset(
    {
        "CI",
        "COLORTERM",
        "LANG",
        "LC_ALL",
        "NO_COLOR",
        "PATH",
        "PYTHONPATH",
        "SHELL",
        "TERM",
        "TMPDIR",
        "UV_CACHE_DIR",
        "VIRTUAL_ENV",
    }
)
_CREDENTIAL_NAME_FRAGMENTS = (
    "ACCESS_KEY",
    "API_KEY",
    "AUTHORIZATION",
    "CLIENT_SECRET",
    "CREDENTIAL",
    "PASSWORD",
    "PRIVATE_KEY",
    "SESSION_TOKEN",
    "TOKEN",
)
_KNOWN_CREDENTIAL_ENVIRONMENT = frozenset(
    {
        "AWS_ACCESS_KEY_ID",
        "AWS_CONFIG_FILE",
        "AWS_CONTAINER_AUTHORIZATION_TOKEN",
        "AWS_CONTAINER_AUTHORIZATION_TOKEN_FILE",
        "AWS_CONTAINER_CREDENTIALS_FULL_URI",
        "AWS_CONTAINER_CREDENTIALS_RELATIVE_URI",
        "AWS_PROFILE",
        "AWS_ROLE_ARN",
        "AWS_ROLE_SESSION_NAME",
        "AWS_SECRET_ACCESS_KEY",
        "AWS_SESSION_TOKEN",
        "AWS_SHARED_CREDENTIALS_FILE",
        "AWS_WEB_IDENTITY_TOKEN_FILE",
        "AZURE_CLIENT_CERTIFICATE_PATH",
        "AZURE_CLIENT_ID",
        "AZURE_CLIENT_SECRET",
        "AZURE_FEDERATED_TOKEN_FILE",
        "AZURE_TENANT_ID",
        "GOOGLE_APPLICATION_CREDENTIALS",
    }
)


def _is_credential_name(name: str) -> bool:
    return name in _KNOWN_CREDENTIAL_ENVIRONMENT or any(
        fragment in name for fragment in _CREDENTIAL_NAME_FRAGMENTS
    )


class CredentialEnvironmentPolicy(ImmutableSchema):
    """Adopter-supplied allowlists for each credential-bearing CI tier.

    The default is hermetic: only ordinary process variables are inherited and
    no credential source is available. Credentialed profiles must explicitly
    name every additional variable that may cross into child processes.
    """

    process_environment: frozenset[str] = Field(
        default=_DEFAULT_PROCESS_ENVIRONMENT,
        min_length=1,
    )
    managed_evaluation_environment: frozenset[str] = frozenset()
    release_environment: frozenset[str] = frozenset()

    @model_validator(mode="after")
    def _validate_environment_names(self) -> CredentialEnvironmentPolicy:
        import re

        names = (
            self.process_environment
            | self.managed_evaluation_environment
            | self.release_environment
        )
        invalid = sorted(name for name in names if re.fullmatch(_ENVIRONMENT_NAME, name) is None)
        if invalid:
            raise ValueError("invalid environment variable names: " + ", ".join(invalid))
        leaked = {name for name in self.process_environment if _is_credential_name(name)}
        if leaked:
            raise ValueError(
                "process_environment must not include credential variables: "
                + ", ".join(sorted(leaked))
            )
        return self

    def allowed_names(self, mode: str) -> frozenset[str]:
        """Return the exact allowlist for one profile credential mode."""

        if mode == "none":
            return self.process_environment
        if mode == "managed_evaluation":
            return self.process_environment | self.managed_evaluation_environment
        if mode == "release":
            return (
                self.process_environment
                | self.managed_evaluation_environment
                | self.release_environment
            )
        raise ValueError(f"unsupported credential mode: {mode}")

    def credential_names(self, mode: str) -> frozenset[str]:
        """Return allowlisted names that can carry authentication material."""

        return frozenset(name for name in self.allowed_names(mode) if _is_credential_name(name))


def isolated_environment(
    policy: CredentialEnvironmentPolicy,
    *,
    mode: str,
    source: Mapping[str, str] | None = None,
    hermetic_home: str | None = None,
) -> dict[str, str]:
    """Build a child environment from an explicit allowlist.

    Every mode receives a clean home and has implicit SDK configuration,
    shared-credential, legacy boto, and instance-metadata discovery disabled.
    Credentialed modes can still consume explicitly allowlisted environment,
    web-identity, or container credentials.
    """

    source_environment = os.environ if source is None else source
    environment = {
        name: source_environment[name]
        for name in policy.allowed_names(mode)
        if name in source_environment
    }
    environment["HOME"] = hermetic_home or os.devnull
    environment["AWS_EC2_METADATA_DISABLED"] = "true"
    environment["BOTO_CONFIG"] = os.devnull
    environment.setdefault("AWS_CONFIG_FILE", os.devnull)
    environment.setdefault("AWS_SHARED_CREDENTIALS_FILE", os.devnull)
    return environment


__all__ = ["CredentialEnvironmentPolicy", "isolated_environment"]
