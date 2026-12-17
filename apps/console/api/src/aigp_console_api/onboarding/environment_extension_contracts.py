"""Additive environment authoring; existing allocation and lifecycle wire stays unchanged."""

from pydantic import Field, model_validator

from agentic_harness.shared.contracts import ImmutableSchema
from aigp_console_api.onboarding_contracts import Environment, Reference


class EnvironmentExtensionPayload(ImmutableSchema):
    organisation_ref: Reference
    environment_refs: tuple[Environment, ...] = Field(min_length=1, max_length=32)
    allocation_policy_refs: tuple[Reference, ...] = Field(min_length=1, max_length=32)

    @model_validator(mode="after")
    def exact_distinct_choices(self):
        if len(self.environment_refs) != len(set(self.environment_refs)):
            raise ValueError("New environment references must be unique")
        if len(self.allocation_policy_refs) != len(set(self.allocation_policy_refs)):
            raise ValueError("New allocation policy references must be unique")
        if len(self.environment_refs) != len(self.allocation_policy_refs):
            raise ValueError("Select exactly one approved policy for every new environment")
        return self
