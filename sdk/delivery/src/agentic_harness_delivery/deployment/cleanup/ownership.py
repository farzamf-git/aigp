"""Public ownership guard used before an AWS adapter is selected."""

from __future__ import annotations

from dataclasses import dataclass

from agentic_harness_delivery.deployment.console import StepError
from agentic_harness_delivery.deployment.contracts.resources import ResourceRef


@dataclass(frozen=True, slots=True)
class OwnershipGuard:
    """Require a stable application token in exact destructive references."""

    token: str

    def __post_init__(self) -> None:
        if not self.token:
            raise ValueError("ownership guard token must not be empty")

    def verify(self, resource: ResourceRef) -> None:
        """Fail before any provider client exists when ownership is not evident."""
        if self.token not in resource.name:
            raise StepError(
                f"refusing to delete {resource.kind.value} '{resource.name}': "
                f"name does not contain '{self.token}'",
                "supply an exact application-owned resource reference",
            )
