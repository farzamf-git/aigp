"""Deterministic command adapters; never imported by HITL runtime code."""

from __future__ import annotations

_COMMAND = (
    "uv",
    "run",
    "--extra",
    "dev",
    "--no-sync",
    "pytest",
    "-q",
    "tests/unit/agentic_hitl/test_aws_sdk_shapes.py",
    "tests/unit/agentic_hitl/test_certification_scope.py",
    "tests/unit/agentic_hitl/test_identity_authorization.py",
    "tests/unit/agentic_hitl/test_ownership_modules.py",
    "tests/unit/agentic_hitl/test_state.py",
)


def local() -> tuple[str, ...]:
    """Return the capability-scoped local HITL command."""

    return _COMMAND


def architecture() -> tuple[str, ...]:
    """Return the HITL architecture command."""

    return _COMMAND


def contracts() -> tuple[str, ...]:
    """Return the HITL contract command."""

    return _COMMAND


def integration_config() -> tuple[str, ...]:
    """Return the configuration integration command."""

    return _COMMAND


def integration_contracts() -> tuple[str, ...]:
    """Return the contracts integration command."""

    return _COMMAND


def integration_identity() -> tuple[str, ...]:
    """Return the identity integration command."""

    return _COMMAND


def integration_policies() -> tuple[str, ...]:
    """Return the policies integration command."""

    return _COMMAND


def integration_observability() -> tuple[str, ...]:
    """Return the observability integration command."""

    return _COMMAND


def integration_durable() -> tuple[str, ...]:
    """Return the durable-execution integration command."""

    return _COMMAND
