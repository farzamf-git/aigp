"""OpenAPI projection for canonical interface contracts."""

from __future__ import annotations

from typing import Any

from agentic_harness.shared.contracts.interfaces.definitions import (
    ErrorContract,
    InterfaceContract,
    InterfaceKind,
)


def project_api_operation(contract: InterfaceContract) -> dict[str, Any]:
    """Return a transport-neutral OpenAPI operation fragment."""

    contract.require_kind(InterfaceKind.API)
    responses: dict[str, Any] = {
        "200": {
            "description": "Successful operation.",
            "content": {"application/json": {"schema": contract.output_schema}},
        }
    }
    for error in contract.errors:
        if error.status_code is not None:
            responses[str(error.status_code)] = {
                "description": error.description,
                "x-error-code": error.code,
                "x-retryable": error.retryable,
                "content": {
                    "application/problem+json": {
                        "schema": _problem_schema(error),
                    }
                },
            }
    return {
        "operationId": contract.name,
        "summary": contract.summary,
        "description": contract.description,
        "x-contract-ref": contract.ref,
        "x-semantic-operation": contract.semantic_operation,
        "x-idempotency": contract.idempotency.value,
        "requestBody": {
            "required": True,
            "content": {"application/json": {"schema": contract.input_schema}},
        },
        "responses": responses,
    }


def _problem_schema(error: ErrorContract) -> dict[str, Any]:
    return {
        "type": "object",
        "additionalProperties": False,
        "required": ["type", "title", "status", "detail", "code", "retryable"],
        "properties": {
            "type": {"type": "string", "format": "uri-reference"},
            "title": {"type": "string", "minLength": 1},
            "status": {"type": "integer", "const": error.status_code},
            "detail": {"type": "string", "minLength": 1},
            "code": {"type": "string", "const": error.code},
            "retryable": {"type": "boolean", "const": error.retryable},
            "retry_after_seconds": {
                "anyOf": [
                    {"type": "integer", "minimum": 1, "maximum": 300},
                    {"type": "null"},
                ]
            },
        },
    }


__all__ = ["project_api_operation"]
