"""Deterministic command adapters; never imported by durable runtime code."""

from __future__ import annotations


def contracts() -> tuple[str, ...]:
    """Return the authority and continuation-contract command."""

    return (
        "uv",
        "run",
        "--extra",
        "dev",
        "--no-sync",
        "pytest",
        "-q",
        "tests/unit/agentic_durable/test_identity_authorization.py",
        "tests/unit/agentic_durable/test_journey_continuation.py",
    )


def architecture() -> tuple[str, ...]:
    """Return the ownership, replay, fencing, and profile command."""

    return (
        "uv",
        "run",
        "--extra",
        "dev",
        "--no-sync",
        "pytest",
        "-q",
        "tests/unit/agentic_durable/test_ownership_refactor.py",
    )


def local() -> tuple[str, ...]:
    """Return the deterministic in-process durable-engine command."""

    return (
        "uv",
        "run",
        "--extra",
        "dev",
        "--no-sync",
        "pytest",
        "-q",
        "tests/unit/agentic_durable/test_durable_engine.py",
    )
