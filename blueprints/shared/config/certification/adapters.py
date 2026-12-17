"""Deterministic command adapters; never imported by Config runtime code."""

from __future__ import annotations


def local() -> tuple[str, ...]:
    """Return the deterministic loading and reference-lifecycle command."""

    return (
        "uv",
        "run",
        "--extra",
        "dev",
        "--no-sync",
        "pytest",
        "-q",
        "tests/unit/agentic_config/test_config_toolkit.py",
    )


def architecture() -> tuple[str, ...]:
    """Return the owner-local configuration-boundary command."""

    return (
        "uv",
        "run",
        "--extra",
        "dev",
        "--no-sync",
        "pytest",
        "-q",
        "tests/unit/agentic_config/test_config_toolkit.py",
    )


def contracts() -> tuple[str, ...]:
    """Return the reusable feature-base contract command."""

    return (
        "uv",
        "run",
        "--extra",
        "dev",
        "--no-sync",
        "pytest",
        "-q",
        "tests/unit/agentic_config/test_config_toolkit.py",
    )
