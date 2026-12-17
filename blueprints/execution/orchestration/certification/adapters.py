"""Deterministic command adapters; never imported by orchestration runtime code."""

from __future__ import annotations


def contracts() -> tuple[str, ...]:
    """Return the typed boundary and safe-evidence command."""

    return (
        "uv",
        "run",
        "--extra",
        "dev",
        "--no-sync",
        "pytest",
        "-q",
        "tests/unit/agentic_orchestration/test_identity_authorization.py",
        "tests/unit/agentic_orchestration/test_journey_evidence.py",
    )


def architecture() -> tuple[str, ...]:
    """Return the topology, profile, and adapter-boundary command."""

    return (
        "uv",
        "run",
        "--extra",
        "dev",
        "--no-sync",
        "pytest",
        "-q",
        "tests/unit/agentic_orchestration/test_parallel_graph.py",
    )


def local() -> tuple[str, ...]:
    """Return the deterministic local-engine command."""

    return (
        "uv",
        "run",
        "--extra",
        "dev",
        "--no-sync",
        "pytest",
        "-q",
        "tests/unit/agentic_orchestration/test_dispatch.py",
        "tests/unit/agentic_orchestration/test_executors.py",
        "tests/unit/agentic_orchestration/test_phase_graph.py",
        "tests/unit/agentic_orchestration/test_governed_graph_v2.py",
    )
