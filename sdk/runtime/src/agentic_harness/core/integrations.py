"""Typed, lazy cross-capability integration declarations."""

from __future__ import annotations

from collections.abc import Callable, Iterator
from contextlib import AbstractContextManager, contextmanager
from dataclasses import dataclass, field
from threading import RLock
from typing import Protocol, runtime_checkable

from pydantic import Field

from agentic_harness.core.adoption import HarnessApplication
from agentic_harness.shared.contracts import ImmutableSchema, IntegrationStatus

IDENTITY_OBSERVABILITY_INTEGRATION = "identity-observability"
UNSET_IDENTITY = object()


class IntegrationDefinition(ImmutableSchema):
    """One expected adapter edge between two selected capabilities."""

    name: str = Field(min_length=1)
    consumer: str = Field(min_length=1)
    provider: str = Field(min_length=1)
    required: bool = True


@runtime_checkable
class IdentityContextProvider(Protocol):
    def __call__(self) -> object | None: ...


@runtime_checkable
class IdentityEvidenceProjector(Protocol):
    def __call__(self, identity: object | None) -> object | None: ...


@runtime_checkable
class EvidenceScopeFactory(Protocol):
    def __call__(self, evidence: object | None) -> AbstractContextManager[None]: ...


@dataclass(frozen=True, slots=True)
class IdentityObservation:
    """Identity and privacy-safe evidence captured at an execution boundary."""

    identity: object | None
    evidence: object | None


@dataclass(frozen=True, slots=True)
class IdentityObservabilityBridge:
    """Composition-owned adapter between Identity and Observability."""

    identity_provider: IdentityContextProvider
    evidence_projector: IdentityEvidenceProjector
    evidence_scope: EvidenceScopeFactory

    def capture(self, identity: object = UNSET_IDENTITY) -> IdentityObservation:
        resolved = self.identity_provider() if identity is UNSET_IDENTITY else identity
        return IdentityObservation(identity=resolved, evidence=self.evidence_projector(resolved))

    @contextmanager
    def bind(self, observation: IdentityObservation) -> Iterator[None]:
        with self.evidence_scope(observation.evidence):
            yield


@dataclass(slots=True)
class _LazyIntegration:
    factory: Callable[[], object]
    singleton: bool
    _resolved: object = field(default=UNSET_IDENTITY, init=False, repr=False)

    def resolve(self) -> object:
        if not self.singleton:
            return self.factory()
        if self._resolved is UNSET_IDENTITY:
            self._resolved = self.factory()
        return self._resolved


class IntegrationRegistry:
    """Register optional cross-capability adapters without importing providers."""

    def __init__(self, application: HarnessApplication) -> None:
        self._selected = frozenset(application.profile.capability_names)
        self._requirements: dict[tuple[str, str, str], IntegrationStatus] = {}
        self._registrations: dict[tuple[str, str, str], _LazyIntegration] = {}
        self._lock = RLock()

    @staticmethod
    def _key(name: str, consumer: str, provider: str) -> tuple[str, str, str]:
        values = tuple(value.strip() for value in (name, consumer, provider))
        if not all(values):
            raise ValueError("integration name, consumer, and provider must not be empty")
        return values

    def _require_selected(self, *capabilities: str) -> None:
        unselected = sorted(set(capabilities) - self._selected)
        if unselected:
            raise ValueError(
                "Integration references unselected capabilities: " + ", ".join(unselected)
            )

    def declare_definition(self, definition: IntegrationDefinition) -> None:
        """Declare a typed integration definition."""

        self.declare(
            definition.name,
            consumer=definition.consumer,
            provider=definition.provider,
            required=definition.required,
        )

    def declare(
        self,
        name: str,
        *,
        consumer: str,
        provider: str,
        required: bool = True,
    ) -> None:
        key = self._key(name, consumer, provider)
        self._require_selected(consumer, provider)
        with self._lock:
            existing = self._requirements.get(key)
            if existing is not None and existing.required != required:
                raise ValueError(f"Integration requirement already declared differently: {name}")
            self._requirements[key] = IntegrationStatus(
                integration=key[0],
                consumer=key[1],
                provider=key[2],
                required=required,
                installed=True,
                configured=True,
                wired=key in self._registrations,
                adapter=(f"{key[2]}:{key[1]}/{key[0]}" if key in self._registrations else None),
            )

    def register(
        self,
        name: str,
        *,
        consumer: str,
        provider: str,
        adapter: object | None = None,
        factory: Callable[[], object] | None = None,
        singleton: bool = True,
    ) -> None:
        key = self._key(name, consumer, provider)
        self._require_selected(consumer, provider)
        if (adapter is None) == (factory is None):
            raise ValueError("register exactly one of adapter or factory")
        resolved_factory = factory if factory is not None else lambda: adapter
        with self._lock:
            if key in self._registrations:
                raise ValueError(f"Integration already registered: {name}")
            self._registrations[key] = _LazyIntegration(resolved_factory, singleton)
            requirement = self._requirements.get(key)
            if requirement is not None:
                self._requirements[key] = requirement.model_copy(
                    update={"wired": True, "adapter": f"{key[2]}:{key[1]}/{key[0]}"}
                )

    def resolve(self, name: str, *, consumer: str, provider: str) -> object:
        key = self._key(name, consumer, provider)
        with self._lock:
            registration = self._registrations.get(key)
            if registration is None:
                raise LookupError(f"Integration is not registered: {name}")
            return registration.resolve()

    def statuses(self) -> tuple[IntegrationStatus, ...]:
        with self._lock:
            keys = set(self._requirements) | set(self._registrations)
            return tuple(
                IntegrationStatus(
                    integration=key[0],
                    consumer=key[1],
                    provider=key[2],
                    required=self._requirements[key].required
                    if key in self._requirements
                    else False,
                    installed=True,
                    configured=True,
                    wired=key in self._registrations,
                    adapter=(f"{key[2]}:{key[1]}/{key[0]}" if key in self._registrations else None),
                )
                for key in sorted(keys)
            )

    def missing_required(self) -> tuple[IntegrationStatus, ...]:
        return tuple(status for status in self.statuses() if status.required and not status.wired)

    def require_valid(self) -> None:
        missing = self.missing_required()
        if missing:
            names = ", ".join(
                f"{status.integration}({status.provider}->{status.consumer})" for status in missing
            )
            raise RuntimeError(f"AIGP composition is missing integrations: {names}")
