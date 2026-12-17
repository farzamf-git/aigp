"""Deterministic command adapters; never imported by FinOps runtime code."""

from __future__ import annotations

_COMMAND = (
    "uv",
    "run",
    "--extra",
    "dev",
    "--no-sync",
    "pytest",
    "-q",
    "tests/unit/agentic_finops/test_finops.py",
    "tests/unit/agentic_finops/test_identity_evidence.py",
    "tests/unit/agentic_finops/test_outbox_processor.py",
    "tests/unit/agentic_finops/test_runtime_processor.py",
)


def local() -> tuple[str, ...]:
    """Return the capability-scoped local FinOps command."""

    return _COMMAND


def architecture() -> tuple[str, ...]:
    """Return the FinOps architecture command."""

    return _COMMAND


def contracts() -> tuple[str, ...]:
    """Return the FinOps contract command."""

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


def integration_observability() -> tuple[str, ...]:
    """Return the observability integration command."""

    return _COMMAND
