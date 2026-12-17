"""Payload-neutral envelopes for component boundary messages."""

from __future__ import annotations

from typing import Any

from pydantic import Field

from agentic_harness.shared.contracts.schema import ImmutableSchema


class ContractEnvelope(ImmutableSchema):
    """A message crossing a component boundary under a named contract."""

    contract: str
    correlation_id: str | None = None
    payload: dict[str, Any] = Field(default_factory=dict)
    attributes: dict[str, Any] = Field(default_factory=dict)


__all__ = ["ContractEnvelope"]
