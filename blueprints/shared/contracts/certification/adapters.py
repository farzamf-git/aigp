"""Deterministic command adapters; never imported by Contracts runtime code."""

from __future__ import annotations


def local() -> tuple[str, ...]:
    """Return the provider-neutral interface behavior command."""

    return (
        "uv",
        "run",
        "--extra",
        "dev",
        "--no-sync",
        "pytest",
        "-q",
        "tests/unit/agentic_contracts/test_interfaces.py",
    )


def architecture() -> tuple[str, ...]:
    """Return the ownership and dependency-boundary command."""

    return (
        "uv",
        "run",
        "--extra",
        "dev",
        "--no-sync",
        "pytest",
        "-q",
        "tests/unit/agentic_contracts/test_module_ownership.py",
    )


def contracts() -> tuple[str, ...]:
    """Return the public evidence and interface contract command."""

    return (
        "uv",
        "run",
        "--extra",
        "dev",
        "--no-sync",
        "pytest",
        "-q",
        "tests/unit/agentic_contracts/test_evidence.py",
        "tests/unit/agentic_contracts/test_interfaces.py",
    )
