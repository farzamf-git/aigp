"""Deterministic command adapters; never imported by Gateway runtime code."""

from __future__ import annotations


def local() -> tuple[str, ...]:
    """Return the local discovery, scoping, and transport command."""

    return (
        "uv",
        "run",
        "--extra",
        "dev",
        "--no-sync",
        "pytest",
        "-q",
        "tests/unit/agentic_gateway/test_tool_scoping.py",
    )


def architecture() -> tuple[str, ...]:
    """Return the target ownership and transport-boundary command."""

    return (
        "uv",
        "run",
        "--extra",
        "dev",
        "--no-sync",
        "pytest",
        "-q",
        "tests/unit/agentic_gateway/test_tool_scoping.py",
    )


def contracts() -> tuple[str, ...]:
    """Return the target, identity, policy, and evidence contract command."""

    return (
        "uv",
        "run",
        "--extra",
        "dev",
        "--no-sync",
        "pytest",
        "-q",
        "tests/unit/agentic_gateway/test_journey_evidence.py",
    )
