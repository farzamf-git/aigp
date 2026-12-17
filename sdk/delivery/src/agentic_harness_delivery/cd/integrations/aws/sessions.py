"""Explicit AWS SDK session construction for continuous-delivery adapters."""

from __future__ import annotations


def boto3_session_factory(**kwargs):
    """Create one boto3 Session without leaking the SDK into neutral modules."""

    import boto3

    return boto3.Session(**kwargs)


__all__ = ["boto3_session_factory"]
