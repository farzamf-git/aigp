"""Deterministic command adapters; never imported by health runtime code."""

from __future__ import annotations

_COMMAND = (
    "uv",
    "run",
    "--extra",
    "dev",
    "--no-sync",
    "pytest",
    "-q",
    "tests/unit/agentic_health/test_health.py",
)


def local() -> tuple[str, ...]:
    """Return the capability-scoped local health command."""

    return _COMMAND


def architecture() -> tuple[str, ...]:
    """Return the health architecture command."""

    return _COMMAND


def contracts() -> tuple[str, ...]:
    """Return the health contract command."""

    return _COMMAND


def integration_config() -> tuple[str, ...]:
    """Return the configuration integration command."""

    return _COMMAND


def integration_contracts() -> tuple[str, ...]:
    """Return the contracts integration command."""

    return _COMMAND


def integration_observability() -> tuple[str, ...]:
    """Return the observability integration command."""

    return _COMMAND


def integration_registry() -> tuple[str, ...]:
    """Return the registry integration command."""

    return _COMMAND


def integration_durable() -> tuple[str, ...]:
    """Return the durable-execution integration command."""

    return _COMMAND


def integration_finops() -> tuple[str, ...]:
    """Return the FinOps integration command."""

    return _COMMAND
