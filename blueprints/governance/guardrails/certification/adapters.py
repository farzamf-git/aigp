"""Deterministic command adapters; never imported by guardrails runtime code."""

from __future__ import annotations

_COMMAND = (
    "uv",
    "run",
    "--extra",
    "dev",
    "--no-sync",
    "pytest",
    "-q",
    "tests/unit/agentic_guardrails/test_agentcore_rollout.py",
    "tests/unit/agentic_guardrails/test_ownership_and_capabilities.py",
)


def local() -> tuple[str, ...]:
    """Return the capability-scoped local guardrails command."""

    return _COMMAND


def architecture() -> tuple[str, ...]:
    """Return the guardrails architecture command."""

    return _COMMAND


def contracts() -> tuple[str, ...]:
    """Return the guardrails contract command."""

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
