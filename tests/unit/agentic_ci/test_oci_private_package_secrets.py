"""Focused tests for value-free BuildKit secret environment inputs."""

from __future__ import annotations

import pytest

from agentic_harness_delivery.ci.integrations.aws.oci import (
    _buildkit_secret_env_options,
)


def test_buildkit_secret_env_options_expose_names_but_not_values() -> None:
    token = "short-lived-codeartifact-token"

    options = _buildkit_secret_env_options(
        {"codeartifact_token": "CODEARTIFACT_AUTH_TOKEN"},
        environment={"CODEARTIFACT_AUTH_TOKEN": token},
        build_argument_names=frozenset({"CODEARTIFACT_PYPI_URL"}),
    )

    assert options == (
        "--secret",
        "id=codeartifact_token,env=CODEARTIFACT_AUTH_TOKEN",
    )
    assert token not in " ".join(options)


@pytest.mark.parametrize(
    ("secret_id", "environment_variable"),
    (
        ("../token", "CODEARTIFACT_AUTH_TOKEN"),
        ("codeartifact_token", "CODEARTIFACT-AUTH-TOKEN"),
    ),
)
def test_buildkit_secret_env_options_reject_invalid_names(
    secret_id: str,
    environment_variable: str,
) -> None:
    with pytest.raises(RuntimeError, match="invalid|must contain"):
        _buildkit_secret_env_options(
            {secret_id: environment_variable},
            environment={environment_variable: "not-read"},
            build_argument_names=frozenset(),
        )


def test_buildkit_secret_env_options_require_the_named_environment_variable() -> None:
    with pytest.raises(RuntimeError, match="requires environment variable"):
        _buildkit_secret_env_options(
            {"codeartifact_token": "CODEARTIFACT_AUTH_TOKEN"},
            environment={},
            build_argument_names=frozenset(),
        )


def test_buildkit_secret_cannot_also_be_a_build_argument() -> None:
    with pytest.raises(RuntimeError, match="must not also be a build argument"):
        _buildkit_secret_env_options(
            {"codeartifact_token": "CODEARTIFACT_AUTH_TOKEN"},
            environment={"CODEARTIFACT_AUTH_TOKEN": "not-read"},
            build_argument_names=frozenset({"CODEARTIFACT_AUTH_TOKEN"}),
        )
