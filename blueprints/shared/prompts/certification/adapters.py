"""Deterministic command adapters; never imported by Prompts runtime code."""

from __future__ import annotations


def local() -> tuple[str, ...]:
    """Return the deterministic quality and lifecycle command."""

    return (
        "uv",
        "run",
        "--extra",
        "dev",
        "--no-sync",
        "pytest",
        "-q",
        "tests/unit/agentic_prompts/test_prompt_quality.py",
    )


def architecture() -> tuple[str, ...]:
    """Return the prompt ownership and adapter-boundary command."""

    return (
        "uv",
        "run",
        "--extra",
        "dev",
        "--no-sync",
        "pytest",
        "-q",
        "tests/unit/agentic_prompts/test_prompt_harness_structure.py",
    )


def contracts() -> tuple[str, ...]:
    """Return the content-free identity and observability contract command."""

    return (
        "uv",
        "run",
        "--extra",
        "dev",
        "--no-sync",
        "pytest",
        "-q",
        "tests/unit/agentic_prompts/test_prompt_identity_observability_lifecycle.py",
    )
