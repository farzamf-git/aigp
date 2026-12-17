"""Provider-neutral create, stabilize, use, delete, and absence verification."""

from __future__ import annotations

import time
from collections.abc import Callable
from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol, TypeVar, runtime_checkable

from agentic_harness_delivery.deployment.console import StepError

T = TypeVar("T")


class ResourceLifecycleState(StrEnum):
    """Normalized states required by a governed asynchronous resource."""

    ABSENT = "absent"
    CREATING = "creating"
    READY = "ready"
    DELETING = "deleting"
    FAILED = "failed"


@dataclass(frozen=True, slots=True)
class ResourceObservation:
    """One provider observation with CloudTrail-correlatable request IDs."""

    state: ResourceLifecycleState
    detail: str | None = None
    provider_request_ids: tuple[str, ...] = ()


@dataclass(frozen=True, slots=True)
class ResourceLifecyclePolicy:
    """Bounded stabilization policy shared by provider adapters."""

    timeout_seconds: float = 600.0
    initial_poll_seconds: float = 1.0
    maximum_poll_seconds: float = 15.0
    backoff_multiplier: float = 1.6

    def __post_init__(self) -> None:
        if self.timeout_seconds <= 0:
            raise ValueError("lifecycle timeout must be positive")
        if self.initial_poll_seconds <= 0:
            raise ValueError("initial poll interval must be positive")
        if self.maximum_poll_seconds < self.initial_poll_seconds:
            raise ValueError("maximum poll interval cannot be below the initial interval")
        if self.backoff_multiplier < 1:
            raise ValueError("poll backoff multiplier must be at least one")


@dataclass(frozen=True, slots=True)
class ResourceLifecycleResult:
    """Auditable result of one normalized resource lifecycle action."""

    action: str
    final_state: ResourceLifecycleState
    observations: tuple[ResourceObservation, ...]
    provider_request_ids: tuple[str, ...]
    poll_attempts: int


@runtime_checkable
class ResourceLifecyclePort(Protocol):
    """Provider adapter for one exact, ownership-verified resource."""

    def create(self) -> tuple[str, ...]: ...

    def observe(self) -> ResourceObservation: ...

    def delete(self) -> tuple[str, ...]: ...


class ResourceLifecycleEngine:
    """Apply consistent asynchronous lifecycle barriers to an exact resource."""

    def __init__(
        self,
        resource_label: str,
        port: ResourceLifecyclePort,
        *,
        policy: ResourceLifecyclePolicy | None = None,
        clock: Callable[[], float] = time.monotonic,
        sleeper: Callable[[float], None] = time.sleep,
    ) -> None:
        self._label = resource_label
        self._port = port
        self._policy = policy or ResourceLifecyclePolicy()
        self._clock = clock
        self._sleeper = sleeper

    def create_and_stabilize(self) -> ResourceLifecycleResult:
        """Create only when absent, then require the resource to become ready."""

        first = self._port.observe()
        observations = [first]
        request_ids = list(first.provider_request_ids)
        if first.state is ResourceLifecycleState.READY:
            return self._result("create", observations, request_ids)
        if first.state is ResourceLifecycleState.FAILED:
            self._raise_failed(first)
        if first.state is ResourceLifecycleState.ABSENT:
            request_ids.extend(self._port.create())
        return self._wait_for(
            action="create",
            desired=ResourceLifecycleState.READY,
            observations=observations,
            request_ids=request_ids,
        )

    def use(self, operation: Callable[[], T]) -> T:
        """Run one operation only while the exact resource is observed ready."""

        observation = self._port.observe()
        if observation.state is not ResourceLifecycleState.READY:
            raise StepError(
                f"{self._label} is {observation.state.value}, not ready for use",
                "stabilize the resource before invoking dependent operations",
            )
        return operation()

    def delete_and_verify_absent(self) -> ResourceLifecycleResult:
        """Issue idempotent deletion and require provider-confirmed absence."""

        request_ids = list(self._port.delete())
        return self._wait_for(
            action="delete",
            desired=ResourceLifecycleState.ABSENT,
            observations=[],
            request_ids=request_ids,
        )

    def _wait_for(
        self,
        *,
        action: str,
        desired: ResourceLifecycleState,
        observations: list[ResourceObservation],
        request_ids: list[str],
    ) -> ResourceLifecycleResult:
        deadline = self._clock() + self._policy.timeout_seconds
        delay = self._policy.initial_poll_seconds
        while self._clock() < deadline:
            observation = self._port.observe()
            observations.append(observation)
            request_ids.extend(observation.provider_request_ids)
            if observation.state is desired:
                return self._result(action, observations, request_ids)
            if observation.state is ResourceLifecycleState.FAILED:
                self._raise_failed(observation)
            self._sleeper(delay)
            delay = min(delay * self._policy.backoff_multiplier, self._policy.maximum_poll_seconds)
        raise StepError(
            f"{self._label} did not reach {desired.value} before timeout",
            "inspect provider lifecycle evidence and dependent resources",
        )

    @staticmethod
    def _result(
        action: str,
        observations: list[ResourceObservation],
        request_ids: list[str],
    ) -> ResourceLifecycleResult:
        return ResourceLifecycleResult(
            action=action,
            final_state=observations[-1].state,
            observations=tuple(observations),
            provider_request_ids=tuple(request_ids),
            poll_attempts=len(observations),
        )

    def _raise_failed(self, observation: ResourceObservation) -> None:
        detail = f": {observation.detail}" if observation.detail else ""
        raise StepError(
            f"{self._label} entered failed state{detail}",
            "inspect provider lifecycle evidence before retrying",
        )
