"""Provider-neutral authorization boundary for review operations."""

from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass
from typing import Protocol, runtime_checkable

type AuthorizationValue = str | int | float | bool | None


@dataclass(frozen=True, slots=True)
class ReviewAuthorizationResource:
    """Reference-only resource facts supplied to an external policy owner."""

    resource_type: str
    resource_ref: str
    tenant_ref: str
    attributes: Mapping[str, AuthorizationValue]


@runtime_checkable
class ReviewAuthorizationDecision(Protocol):
    """Minimum decision evidence consumed by the HITL sequence."""

    decision_id: str


@runtime_checkable
class ReviewAuthorizationPort(Protocol):
    """Identity/policy-owned decision provider invoked by the HITL sequence."""

    def authorize(
        self,
        *,
        context: object | None,
        action: str,
        resource: ReviewAuthorizationResource,
        attributes: Mapping[str, AuthorizationValue],
    ) -> ReviewAuthorizationDecision: ...


__all__ = [
    "AuthorizationValue",
    "ReviewAuthorizationDecision",
    "ReviewAuthorizationPort",
    "ReviewAuthorizationResource",
]
