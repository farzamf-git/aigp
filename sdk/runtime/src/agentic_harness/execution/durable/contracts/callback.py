"""Idempotent lifecycle callback commands."""

from __future__ import annotations

from dataclasses import dataclass


@dataclass(frozen=True, slots=True)
class SuspendCommand:
    execution_id: str
    reason: str
    external_ref: str
    idempotency_key: str
    request_digest: str


@dataclass(frozen=True, slots=True)
class CancelCommand:
    execution_id: str
    reason_ref: str
    idempotency_key: str
    request_digest: str


@dataclass(frozen=True, slots=True)
class CompensationCommand:
    execution_id: str
    compensation_ref: str
    idempotency_key: str
    request_digest: str


__all__ = ["CancelCommand", "CompensationCommand", "SuspendCommand"]
