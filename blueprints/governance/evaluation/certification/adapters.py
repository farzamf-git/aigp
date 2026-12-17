"""Deterministic command adapters; never imported by evaluation runtime code."""

from __future__ import annotations

_COMMAND = (
    "uv",
    "run",
    "--extra",
    "dev",
    "--no-sync",
    "pytest",
    "-q",
    "tests/unit/agentic_evaluation/test_architecture_efficiency.py",
    "tests/unit/agentic_evaluation/test_evaluators.py",
    "tests/unit/agentic_evaluation/test_failover_optimization.py",
    "tests/unit/agentic_evaluation/test_harness_subjects.py",
    "tests/unit/agentic_evaluation/test_identity_controls.py",
    "tests/unit/agentic_evaluation/test_models.py",
    "tests/unit/agentic_evaluation/test_reports.py",
    "tests/unit/agentic_evaluation/test_runner.py",
    "tests/unit/agentic_evaluation/test_suite.py",
)


def local() -> tuple[str, ...]:
    """Return the capability-scoped local evaluation command."""

    return _COMMAND


def architecture() -> tuple[str, ...]:
    """Return the evaluation architecture command."""

    return _COMMAND


def contracts() -> tuple[str, ...]:
    """Return the evaluation contract command."""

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


def integration_health() -> tuple[str, ...]:
    """Return the health integration command."""

    return _COMMAND


def integration_finops() -> tuple[str, ...]:
    """Return the FinOps integration command."""

    return _COMMAND


def integration_inference() -> tuple[str, ...]:
    """Return the inference integration command."""

    return _COMMAND


def integration_routing() -> tuple[str, ...]:
    """Return the routing integration command."""

    return _COMMAND
