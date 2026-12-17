"""Deterministic command adapters; never imported by deployment runtime code."""

from __future__ import annotations

_COMMAND = (
    "uv",
    "run",
    "--extra",
    "dev",
    "--no-sync",
    "pytest",
    "-q",
    "tests/unit/agentic_deployment/test_cloudformation_execution_role.py",
    "tests/unit/agentic_deployment/test_resource_lifecycle.py",
)


def contracts() -> tuple[str, ...]:
    """Return the deployment contract command."""

    return _COMMAND


def architecture() -> tuple[str, ...]:
    """Return the deployment architecture command."""

    return _COMMAND


def local() -> tuple[str, ...]:
    """Return the capability-scoped local deployment command."""

    return _COMMAND


def lifecycle() -> tuple[str, ...]:
    """Return the deployment lifecycle command."""

    return _COMMAND


def integration_observability() -> tuple[str, ...]:
    """Return the observability integration command."""

    return _COMMAND
