"""Deterministic command adapters; never imported by AWS runtime code."""

from __future__ import annotations


def local() -> tuple[str, ...]:
    """Return the deterministic client-construction command."""

    return (
        "uv",
        "run",
        "--extra",
        "dev",
        "--no-sync",
        "pytest",
        "-q",
        "tests/unit/agentic_aws/test_clients.py",
    )


def architecture() -> tuple[str, ...]:
    """Return the AWS boundary and retry-profile command."""

    return local()


def contracts() -> tuple[str, ...]:
    """Return the Config-to-AWS environment contract command."""

    return local()
