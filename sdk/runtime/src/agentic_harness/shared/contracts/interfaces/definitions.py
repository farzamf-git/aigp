"""Canonical, serializable definitions for public agentic interfaces."""

from __future__ import annotations

from collections.abc import Iterable, Mapping
from enum import StrEnum
from typing import Any

from pydantic import BaseModel, Field, field_serializer

from agentic_harness.shared.contracts.schema import ImmutableSchema

_OPERATION_PATTERN = r"^[A-Za-z][A-Za-z0-9_.-]{2,127}$"
_VERSION_PATTERN = r"^v[1-9][0-9]*$"


class InterfaceKind(StrEnum):
    """Supported projections of one typed operation."""

    API = "api"
    MCP_TOOL = "mcp_tool"
    TOOL = "tool"
    STRUCTURED_OUTPUT = "structured_output"


class IdempotencySemantics(StrEnum):
    """How repeat invocations of an operation are interpreted."""

    NONE = "none"
    IDEMPOTENT = "idempotent"
    IDEMPOTENCY_KEY = "idempotency_key"


class PaginationSemantics(StrEnum):
    """Pagination convention used by an operation."""

    NONE = "none"
    CURSOR = "cursor"


class ErrorContract(ImmutableSchema):
    """Stable machine-readable error exposed by an interface."""

    code: str = Field(pattern=r"^[A-Z][A-Z0-9_]{1,127}$")
    description: str = Field(min_length=1, max_length=1024)
    retryable: bool = False
    status_code: int | None = Field(default=None, ge=400, le=599)


class InterfaceContract(ImmutableSchema):
    """One canonical operation projected to API, MCP, tools, or model output."""

    contract_id: str = Field(pattern=_OPERATION_PATTERN)
    version: str = Field(default="v1", pattern=_VERSION_PATTERN)
    semantic_operation: str = Field(pattern=_OPERATION_PATTERN)
    name: str = Field(pattern=_OPERATION_PATTERN)
    summary: str = Field(min_length=1, max_length=256)
    description: str = Field(min_length=1, max_length=4096)
    kinds: frozenset[InterfaceKind] = Field(min_length=1)
    input_schema: dict[str, Any]
    output_schema: dict[str, Any]
    errors: tuple[ErrorContract, ...] = ()
    idempotency: IdempotencySemantics = IdempotencySemantics.NONE
    pagination: PaginationSemantics = PaginationSemantics.NONE
    sensitive_fields: tuple[str, ...] = ()
    read_only: bool = False
    destructive: bool = False
    open_world: bool = False
    deprecated: bool = False
    replacement_ref: str | None = None

    @property
    def ref(self) -> str:
        """Return the stable versioned contract reference."""

        return f"{self.contract_id}@{self.version}"

    @field_serializer("kinds")
    def _serialize_kinds(self, kinds: frozenset[InterfaceKind]) -> list[str]:
        return sorted(kind.value for kind in kinds)

    @classmethod
    def from_models(
        cls,
        *,
        contract_id: str,
        semantic_operation: str,
        name: str,
        summary: str,
        description: str,
        kinds: Iterable[InterfaceKind],
        input_model: type[BaseModel],
        output_model: type[BaseModel],
        version: str = "v1",
        errors: Iterable[ErrorContract] = (),
        idempotency: IdempotencySemantics = IdempotencySemantics.NONE,
        pagination: PaginationSemantics = PaginationSemantics.NONE,
        sensitive_fields: Iterable[str] = (),
        read_only: bool = False,
        destructive: bool = False,
        open_world: bool = False,
    ) -> InterfaceContract:
        """Build a contract from application-owned Pydantic models."""

        input_schema = input_model.model_json_schema(mode="validation")
        output_schema = output_model.model_json_schema(mode="serialization")
        _require_strict_object(input_schema, "input")
        _require_strict_object(output_schema, "output")
        return cls(
            contract_id=contract_id,
            version=version,
            semantic_operation=semantic_operation,
            name=name,
            summary=summary,
            description=description,
            kinds=frozenset(kinds),
            input_schema=input_schema,
            output_schema=output_schema,
            errors=tuple(errors),
            idempotency=idempotency,
            pagination=pagination,
            sensitive_fields=tuple(sensitive_fields),
            read_only=read_only,
            destructive=destructive,
            open_world=open_world,
        )

    def project_api_operation(self) -> dict[str, Any]:
        """Return a transport-neutral OpenAPI operation fragment."""

        from agentic_harness.shared.contracts.interfaces.projections.openapi import (
            project_api_operation,
        )

        return project_api_operation(self)

    def project_mcp_tool(self) -> dict[str, Any]:
        """Return an MCP tool definition derived from the same contract."""

        from agentic_harness.shared.contracts.interfaces.projections.mcp import project_mcp_tool

        return project_mcp_tool(self)

    def project_tool(self) -> dict[str, Any]:
        """Return a generic model-tool definition."""

        from agentic_harness.shared.contracts.interfaces.projections.tool import project_tool

        return project_tool(self)

    def project_structured_output(self) -> dict[str, Any]:
        """Return a strict structured-output definition."""

        from agentic_harness.shared.contracts.interfaces.projections.structured_output import (
            project_structured_output,
        )

        return project_structured_output(self)

    def require_kind(self, kind: InterfaceKind) -> None:
        """Raise when this contract does not declare ``kind``."""

        if kind not in self.kinds:
            raise ValueError(f"{self.ref} does not declare the {kind.value} projection")

    def _require_kind(self, kind: InterfaceKind) -> None:
        """Compatibility alias for the former private projection helper."""

        self.require_kind(kind)


def _require_strict_object(schema: Mapping[str, Any], label: str) -> None:
    if schema.get("type") != "object":
        raise ValueError(f"{label} contract must be an object schema")
    if schema.get("additionalProperties") is not False:
        raise ValueError(f"{label} model must reject unknown top-level fields")


__all__ = [
    "ErrorContract",
    "IdempotencySemantics",
    "InterfaceContract",
    "InterfaceKind",
    "PaginationSemantics",
]
