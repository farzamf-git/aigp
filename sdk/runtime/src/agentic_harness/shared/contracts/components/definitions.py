"""Definitions for typed boundaries between components.

A *component contract* is the declared, versioned interface at a boundary —
agent -> agent, agent -> tool, agent -> API/model, tool -> API. It gives every hop a common,
inspectable envelope so payloads can be validated, correlated, and registered
(see ``agentic_harness.control_plane.registry``) uniformly, regardless of the concrete domain payload
they carry.

This module is intentionally payload-agnostic: the envelope carries an opaque
``payload`` mapping, and the concrete typed models for a given boundary are
supplied by the application (consumer schemas) or another reusable module. The
value here is the *shape and metadata* of the contract, not the domain content.
"""

from __future__ import annotations

from enum import StrEnum
from typing import Any

from pydantic import Field

from agentic_harness.shared.contracts.schema import ImmutableSchema


class ContractKind(StrEnum):
    """The kind of boundary a contract describes."""

    AGENT_TO_AGENT = "agent_to_agent"
    AGENT_TO_TOOL = "agent_to_tool"
    AGENT_TO_API = "agent_to_api"
    AGENT_TO_MODEL = "agent_to_model"
    TOOL_TO_API = "tool_to_api"
    API_TO_CLIENT = "api_to_client"
    GUARDRAIL = "guardrail"


class ComponentContract(ImmutableSchema):
    """A declared interface between two named components.

    Identifies the boundary (``kind``), the endpoints (``source``/``target``),
    and a version so a registry can track compatibility. ``input_schema_ref`` and
    ``output_schema_ref`` are opaque references (e.g. a schema name, an OpenAPI
    operation id, or a prompt/tool id) that the owning system resolves — the
    contract records *that* there is a typed interface and *which*, not the
    concrete Pydantic classes.
    """

    name: str
    kind: ContractKind
    version: str = "v1"
    source: str
    target: str
    input_schema_ref: str | None = None
    output_schema_ref: str | None = None
    description: str | None = None
    attributes: dict[str, Any] = Field(default_factory=dict)

    @property
    def ref(self) -> str:
        """Compact, stampable reference: ``<name>@<version>``."""
        return f"{self.name}@{self.version}"


__all__ = ["ComponentContract", "ContractKind"]
