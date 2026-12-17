"""Dependency-closing AIGP profile construction."""

from __future__ import annotations

from pydantic import Field, model_validator

from agentic_harness.core.capabilities import (
    CAPABILITIES,
    CAPABILITY_BY_NAME,
    HarnessCapability,
    HarnessDomain,
)
from agentic_harness.shared.contracts import ImmutableSchema


class HarnessProfile(ImmutableSchema):
    """A dependency-complete, immutable application capability selection."""

    name: str = Field(min_length=1)
    capabilities: tuple[HarnessCapability, ...]

    @model_validator(mode="after")
    def _validate_dependency_closure(self) -> HarnessProfile:
        names = [capability.name for capability in self.capabilities]
        if len(names) != len(set(names)):
            raise ValueError("AIGP profile capability names must be unique")
        selected = set(names)
        missing = sorted(
            {
                dependency
                for capability in self.capabilities
                for dependency in capability.dependencies
                if dependency not in selected
            }
        )
        if missing:
            raise ValueError(f"AIGP profile is missing dependencies: {', '.join(missing)}")
        return self

    @property
    def capability_names(self) -> tuple[str, ...]:
        return tuple(capability.name for capability in self.capabilities)

    @property
    def distributions(self) -> tuple[str, ...]:
        return tuple(capability.distribution for capability in self.capabilities)

    def has(self, capability_name: str) -> bool:
        return capability_name in self.capability_names


PROFILE_GROUPS: dict[str, tuple[str, ...]] = {
    domain.value: tuple(
        capability.name for capability in CAPABILITIES if capability.domain is domain
    )
    for domain in HarnessDomain
}
_REQUIRED_CAPABILITIES = tuple(
    capability.name for capability in CAPABILITIES if capability.required
)
PROFILE_GROUPS.update(
    {
        "core": _REQUIRED_CAPABILITIES,
        "invocation": ("cache", "gateway", "inference", "registry", "routing"),
        "knowledge": ("rag",),
        "stateful": ("durable", "memory"),
        "agentcore-runtime": ("health", "orchestration", "agentcore_runtime"),
        "runtime": ("health", "orchestration", "agentcore_runtime"),
    }
)


def _include_dependencies(selected: set[str]) -> None:
    pending = list(selected)
    while pending:
        capability = CAPABILITY_BY_NAME[pending.pop()]
        for dependency in capability.dependencies:
            if dependency not in selected:
                selected.add(dependency)
                pending.append(dependency)


def build_profile(*selections: str, name: str | None = None) -> HarnessProfile:
    """Build a profile with mandatory shared and transitive requirements included."""

    selected = {capability.name for capability in CAPABILITIES if capability.required}
    requested = selections or ("shared",)
    for selection in requested:
        if selection == "full":
            selected.update(CAPABILITY_BY_NAME)
        elif selection in PROFILE_GROUPS:
            selected.update(PROFILE_GROUPS[selection])
        elif selection in CAPABILITY_BY_NAME:
            selected.add(selection)
        else:
            raise ValueError(f"Unknown AIGP capability or profile group: {selection}")
    _include_dependencies(selected)
    capabilities = tuple(capability for capability in CAPABILITIES if capability.name in selected)
    return HarnessProfile(name=name or "+".join(requested), capabilities=capabilities)


CORE_PROFILE = build_profile(*_REQUIRED_CAPABILITIES, name="core")
FULL_PROFILE = build_profile("full", name="full")
