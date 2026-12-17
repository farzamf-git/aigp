"""Deterministic RAG certification commands; never imported by runtime code."""

from __future__ import annotations


def contracts() -> tuple[str, ...]:
    """Return the provider-free public-contract certification command."""

    return (
        "uv",
        "run",
        "--extra",
        "dev",
        "--no-sync",
        "pytest",
        "-q",
        "tests/unit/agentic_rag/test_documentation.py",
        "tests/unit/agentic_rag/test_certification_manifest.py",
    )


def architecture() -> tuple[str, ...]:
    """Return the ownership and architecture certification command."""

    return (
        "uv",
        "run",
        "--extra",
        "dev",
        "--no-sync",
        "pytest",
        "-q",
        "tests/unit/agentic_rag/test_architecture_boundaries.py",
    )


def local() -> tuple[str, ...]:
    """Return the deterministic local provider certification command."""

    return (
        "uv",
        "run",
        "--extra",
        "dev",
        "--no-sync",
        "pytest",
        "-q",
        "tests/unit/agentic_rag/test_local_provider.py",
    )
