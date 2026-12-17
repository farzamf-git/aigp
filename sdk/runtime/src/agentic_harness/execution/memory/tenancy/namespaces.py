"""Safe namespace templates and AgentCore namespace-variable validation."""

from __future__ import annotations

import re
from collections.abc import Mapping

from pydantic import Field, model_validator

from agentic_harness.execution.memory.errors import MemoryConfigurationError
from agentic_harness.shared.contracts import ImmutableSchema

_TEMPLATE_PATTERN = re.compile(r"^[A-Za-z0-9_/-]*(?:\{[A-Za-z][A-Za-z0-9]*\}[A-Za-z0-9_/-]*)*$")
_VARIABLE_PATTERN = re.compile(r"^[a-z][a-z0-9]*$")
_VALUE_PATTERN = re.compile(r"^[a-z0-9][a-z0-9_-]*$")
_ACTUAL_NAMESPACE_PATTERN = re.compile(
    r"^[A-Za-z0-9/*][A-Za-z0-9-_/*]*(?::[A-Za-z0-9-_/*]+)*[A-Za-z0-9-_/*]*$"
)
_PLACEHOLDER_PATTERN = re.compile(r"\{([A-Za-z][A-Za-z0-9]*)\}")
_RESERVED_VARIABLES = frozenset({"memoryStrategyId", "actorId", "sessionId"})


def validate_namespace(namespace: str, *, allow_wildcards: bool = False) -> str:
    """Validate an actual AgentCore namespace.

    Wildcards are rejected by default because writes should always target one
    concrete namespace. Callers may opt in for provider operations that support
    namespace paths.
    """
    if not 1 <= len(namespace) <= 1024 or not _ACTUAL_NAMESPACE_PATTERN.fullmatch(namespace):
        raise MemoryConfigurationError("invalid AgentCore namespace")
    if not allow_wildcards and "*" in namespace:
        raise MemoryConfigurationError("wildcards are not allowed in concrete namespaces")
    if "//" in namespace or ".." in namespace:
        raise MemoryConfigurationError("namespace contains an unsafe path segment")
    return namespace


class NamespaceTemplate(ImmutableSchema):
    """A hierarchical namespace template rendered from bounded identifiers."""

    template: str = Field(min_length=1, max_length=512)
    allowed_values: dict[str, tuple[str, ...]] = Field(default_factory=dict)
    variable_patterns: dict[str, str] = Field(default_factory=dict)

    @model_validator(mode="after")
    def _validate_template(self) -> NamespaceTemplate:
        if not _TEMPLATE_PATTERN.fullmatch(self.template) or ".." in self.template:
            raise ValueError("invalid AgentCore namespace template")
        variables = set(self.variables)
        if not variables:
            raise ValueError("namespace template must contain at least one variable")
        if variables & _RESERVED_VARIABLES:
            raise ValueError("namespace template uses a reserved variable")
        unknown = (set(self.allowed_values) | set(self.variable_patterns)) - variables
        if unknown:
            raise ValueError(f"namespace validation configured for unknown variables: {unknown}")
        for name in variables:
            if not _VARIABLE_PATTERN.fullmatch(name):
                raise ValueError(f"invalid namespace variable name: {name}")
        for values in self.allowed_values.values():
            if not 1 <= len(values) <= 10:
                raise ValueError("allowed namespace values must contain 1 to 10 entries")
            if any(not _VALUE_PATTERN.fullmatch(value) or len(value) > 64 for value in values):
                raise ValueError("invalid allowed namespace value")
        for pattern in self.variable_patterns.values():
            if not 1 <= len(pattern) <= 64:
                raise ValueError("namespace variable regex must contain 1 to 64 characters")
            re.compile(pattern)
        return self

    @property
    def variables(self) -> tuple[str, ...]:
        """Variables in first-appearance order."""
        return tuple(dict.fromkeys(_PLACEHOLDER_PATTERN.findall(self.template)))

    def render(self, values: Mapping[str, str]) -> str:
        """Render a concrete namespace after validating every variable."""
        expected = set(self.variables)
        supplied = set(values)
        if supplied != expected:
            raise MemoryConfigurationError(
                f"namespace variables must be exactly {sorted(expected)}; got {sorted(supplied)}"
            )
        rendered = self.template
        for name in self.variables:
            value = values[name]
            if not _VALUE_PATTERN.fullmatch(value) or len(value) > 64:
                raise MemoryConfigurationError(f"invalid namespace value for {name}")
            allowed = self.allowed_values.get(name)
            if allowed and value not in allowed:
                raise MemoryConfigurationError(f"namespace value for {name} is not allowed")
            pattern = self.variable_patterns.get(name)
            if pattern and not re.fullmatch(pattern, value):
                raise MemoryConfigurationError(f"namespace value for {name} does not match policy")
            rendered = rendered.replace(f"{{{name}}}", value)
        return validate_namespace(rendered)
