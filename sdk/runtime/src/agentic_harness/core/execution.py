"""Framework-neutral execution context for composed AIGP adapters."""

from __future__ import annotations

from collections.abc import Callable, Iterator, Mapping
from contextlib import AbstractContextManager, ExitStack, contextmanager
from contextvars import ContextVar
from dataclasses import dataclass, field
from types import MappingProxyType

from agentic_harness.core.integrations import UNSET_IDENTITY, IdentityObservabilityBridge


@dataclass(frozen=True, slots=True)
class HarnessExecutionContext:
    """Execution state shared by independently reusable capability adapters."""

    journey_id: str
    identity: object | None
    identity_evidence: object | None
    authority: object | None = None
    attributes: Mapping[str, object] = field(default_factory=lambda: MappingProxyType({}))


ExecutionBinder = Callable[[HarnessExecutionContext], AbstractContextManager[None]]
_CURRENT_EXECUTION: ContextVar[HarnessExecutionContext | None] = ContextVar(
    "agentic_harness_execution",
    default=None,
)


def current_execution_context() -> HarnessExecutionContext | None:
    """Return the execution context active in the current async task."""

    return _CURRENT_EXECUTION.get()


class HarnessExecutionScope:
    """Bind identity evidence and optional package contexts for one journey."""

    def __init__(
        self,
        bridge: IdentityObservabilityBridge,
        *,
        binders: tuple[ExecutionBinder, ...] = (),
    ) -> None:
        self._bridge = bridge
        self._binders = binders

    @contextmanager
    def activate(
        self,
        journey_id: str,
        *,
        identity: object = UNSET_IDENTITY,
        authority: object | None = None,
        attributes: Mapping[str, object] | None = None,
    ) -> Iterator[HarnessExecutionContext]:
        normalized_journey_id = journey_id.strip()
        if not normalized_journey_id:
            raise ValueError("journey_id must not be empty")
        observation = self._bridge.capture(identity)
        execution = HarnessExecutionContext(
            journey_id=normalized_journey_id,
            identity=observation.identity,
            identity_evidence=observation.evidence,
            authority=authority,
            attributes=MappingProxyType(dict(attributes or {})),
        )
        token = _CURRENT_EXECUTION.set(execution)
        try:
            with ExitStack() as stack:
                stack.enter_context(self._bridge.bind(observation))
                for binder in self._binders:
                    stack.enter_context(binder(execution))
                yield execution
        finally:
            _CURRENT_EXECUTION.reset(token)
