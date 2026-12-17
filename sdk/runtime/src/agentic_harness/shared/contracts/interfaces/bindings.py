"""Runtime bindings from serializable interface contracts to application models."""

from __future__ import annotations

from typing import Any

from pydantic import BaseModel

from agentic_harness.shared.contracts.interfaces.definitions import InterfaceContract


class BoundInterfaceContract[InputModel: BaseModel, OutputModel: BaseModel]:
    """Runtime validation binding for a serializable interface contract."""

    def __init__(
        self,
        definition: InterfaceContract,
        *,
        input_model: type[InputModel],
        output_model: type[OutputModel],
    ) -> None:
        self.definition = definition
        self.input_model = input_model
        self.output_model = output_model
        if definition.input_schema != input_model.model_json_schema(mode="validation"):
            raise ValueError("input model does not match the published contract schema")
        if definition.output_schema != output_model.model_json_schema(mode="serialization"):
            raise ValueError("output model does not match the published contract schema")

    def validate_input(self, value: Any) -> InputModel:
        """Validate an input against the application-owned model."""

        if isinstance(value, BaseModel):
            value = value.model_dump(mode="python")
        return self.input_model.model_validate(value)

    def validate_output(self, value: Any) -> OutputModel:
        """Validate an output against the application-owned model."""

        if isinstance(value, BaseModel):
            value = value.model_dump(mode="python")
        return self.output_model.model_validate(value)


__all__ = ["BoundInterfaceContract"]
