"""Provider-neutral tests for interface ownership modules."""

from __future__ import annotations

import pytest
from pydantic import BaseModel, ConfigDict

from agentic_harness.shared.contracts.interfaces import (
    BoundInterfaceContract,
    ContractCatalog,
    ErrorContract,
    IdempotencySemantics,
    InterfaceContract,
    InterfaceKind,
    compare_contracts,
)


class _StrictModel(BaseModel):
    model_config = ConfigDict(extra="forbid")


class _InputV1(_StrictModel):
    value: str


class _InputV2(_StrictModel):
    value: str
    required_count: int


class _Output(_StrictModel):
    category: str


def _contract(*, version: str = "v1", input_model: type[BaseModel] = _InputV1):
    return InterfaceContract.from_models(
        contract_id="example.operation",
        version=version,
        semantic_operation="example.operation",
        name="exampleOperation",
        summary="Example operation",
        description="Exercise every provider-neutral interface projection.",
        kinds=(
            InterfaceKind.API,
            InterfaceKind.MCP_TOOL,
            InterfaceKind.TOOL,
            InterfaceKind.STRUCTURED_OUTPUT,
        ),
        input_model=input_model,
        output_model=_Output,
        errors=(
            ErrorContract(
                code="INVALID_INPUT",
                description="The input was invalid.",
                status_code=400,
            ),
        ),
        idempotency=IdempotencySemantics.IDEMPOTENT,
        read_only=True,
    )


def test_canonical_definition_projects_every_supported_interface() -> None:
    contract = _contract()

    assert contract.project_api_operation()["x-contract-ref"] == contract.ref
    assert contract.project_mcp_tool()["annotations"]["readOnlyHint"] is True
    assert contract.project_tool()["output_schema"]["additionalProperties"] is False
    assert contract.project_structured_output()["strict"] is True


def test_bindings_catalog_and_compatibility_remain_behaviorally_stable() -> None:
    contract = _contract()
    binding = BoundInterfaceContract(
        contract,
        input_model=_InputV1,
        output_model=_Output,
    )
    catalog = ContractCatalog((contract,))

    assert binding.validate_input({"value": "ok"}).value == "ok"
    assert binding.validate_output({"category": "example"}).category == "example"
    assert catalog.resolve(contract.ref) is contract
    assert catalog.for_semantic_operation("example.operation") == (contract,)

    report = compare_contracts(
        contract,
        _contract(version="v2", input_model=_InputV2),
    )
    assert report.compatible is False
    assert any(change.path == "input.required_count" for change in report.changes)


def test_projection_requires_an_explicit_declared_kind() -> None:
    contract = _contract().model_copy(update={"kinds": frozenset({InterfaceKind.API})})

    with pytest.raises(ValueError, match="mcp_tool"):
        contract.project_mcp_tool()
