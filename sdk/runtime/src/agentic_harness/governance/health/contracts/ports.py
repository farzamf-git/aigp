"""Dependency-inversion ports owned by the Health capability."""

from __future__ import annotations

from collections.abc import Callable
from typing import Any, Protocol, runtime_checkable

from agentic_harness.governance.health.contracts.models import (
    ComponentRef,
    HealthGateDecision,
    HealthScope,
    HealthSignal,
)

ReadinessCheck = Callable[[], bool | tuple[bool, str] | Any]


@runtime_checkable
class HealthStore(Protocol):
    def put(self, signal: HealthSignal) -> None: ...

    def signals(self, component: ComponentRef) -> list[HealthSignal]: ...

    def components(self, scope: HealthScope) -> list[ComponentRef]: ...


@runtime_checkable
class HealthGate(Protocol):
    def __call__(self, target: Any) -> HealthGateDecision: ...


@runtime_checkable
class HealthEventHook(Protocol):
    def __call__(self, name: str, attributes: dict[str, Any]) -> None: ...


@runtime_checkable
class HealthAuthorizationPort(Protocol):
    """Identity/policy-owned authorization for a health operation and scope."""

    def authorize(self, *, action: str, scope: HealthScope, resource_ref: str) -> None: ...


@runtime_checkable
class HealthInventoryPort(Protocol):
    """Registry/deployment-owned exact component inventory."""

    def components(self, scope: HealthScope) -> tuple[ComponentRef, ...]: ...


@runtime_checkable
class HealthEvidenceConsumer(Protocol):
    """A public port used by Durable, Evaluation, FinOps, and other producers."""

    def publish(self, signal: HealthSignal, **kwargs: Any) -> HealthSignal: ...
