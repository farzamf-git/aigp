"""Deterministic dispatch for already-declared typed intents."""

from __future__ import annotations

import contextlib
from collections.abc import Callable, Iterable, Mapping
from enum import StrEnum
from typing import Any

from pydantic import Field

from agentic_harness.shared.contracts import ImmutableSchema


class DispatchSource(StrEnum):
    FREE_FORM = "free_form"
    UI_ACTION = "ui_action"
    API_OPERATION = "api_operation"
    MCP_TOOL = "mcp_tool"
    INTERNAL_EVENT = "internal_event"


class DispatchRequest(ImmutableSchema):
    operation: str = Field(min_length=1, max_length=256)
    source: DispatchSource
    allowed_targets: tuple[str, ...] = ()
    attributes: dict[str, str | int | bool] = Field(default_factory=dict)


class DispatchDecision(ImmutableSchema):
    operation: str
    source: DispatchSource
    target: str
    rule_id: str
    classifier_bypassed: bool = True
    reason: str = "declared-intent"


class DispatchRule(ImmutableSchema):
    rule_id: str = Field(min_length=1, max_length=128)
    operation: str = Field(min_length=1, max_length=256)
    target: str = Field(min_length=1, max_length=256)
    sources: frozenset[DispatchSource] = frozenset(
        {
            DispatchSource.UI_ACTION,
            DispatchSource.API_OPERATION,
            DispatchSource.MCP_TOOL,
            DispatchSource.INTERNAL_EVENT,
        }
    )
    required_attributes: dict[str, str | int | bool] = Field(default_factory=dict)

    def matches(self, request: DispatchRequest) -> bool:
        return (
            request.source in self.sources
            and request.operation == self.operation
            and all(
                request.attributes.get(key) == value
                for key, value in self.required_attributes.items()
            )
        )


DispatchEventHook = Callable[..., None]


class DeterministicDispatcher:
    """Resolve declared intents without a model and enforce target allowlists."""

    def __init__(
        self,
        rules: Iterable[DispatchRule],
        *,
        on_event: DispatchEventHook | None = None,
    ) -> None:
        rule_list = tuple(rules)
        ids = [rule.rule_id for rule in rule_list]
        if len(ids) != len(set(ids)):
            raise ValueError("dispatch rule ids must be unique")
        keys = [
            (rule.operation, tuple(sorted(source.value for source in rule.sources)))
            for rule in rule_list
        ]
        if len(keys) != len(set(keys)):
            raise ValueError("dispatch operation/source mappings must be unique")
        self._rules = rule_list
        self._on_event = on_event

    def dispatch(self, request: DispatchRequest) -> DispatchDecision | None:
        if request.source is DispatchSource.FREE_FORM:
            self._emit(
                "orchestration.dispatch",
                operation=request.operation,
                source=request.source.value,
                selected=False,
                classifier_bypassed=False,
                reason="free-form",
            )
            return None
        for rule in self._rules:
            if not rule.matches(request):
                continue
            if request.allowed_targets and rule.target not in request.allowed_targets:
                self._emit(
                    "orchestration.dispatch",
                    operation=request.operation,
                    source=request.source.value,
                    selected=False,
                    classifier_bypassed=True,
                    reason="target-not-allowed",
                    rule_id=rule.rule_id,
                )
                raise PermissionError("deterministic dispatch target is not allowed")
            decision = DispatchDecision(
                operation=request.operation,
                source=request.source,
                target=rule.target,
                rule_id=rule.rule_id,
            )
            self._emit(
                "orchestration.dispatch",
                operation=request.operation,
                source=request.source.value,
                target=rule.target,
                rule_id=rule.rule_id,
                selected=True,
                classifier_bypassed=True,
                reason=decision.reason,
            )
            return decision
        self._emit(
            "orchestration.dispatch",
            operation=request.operation,
            source=request.source.value,
            selected=False,
            classifier_bypassed=True,
            reason="no-declared-rule",
        )
        return None

    def _emit(self, event: str, **fields: Any) -> None:
        if self._on_event is None:
            return
        with contextlib.suppress(Exception):
            self._on_event(event, **fields)


def dispatcher_from_operations(
    operations: Mapping[str, str],
    *,
    source: DispatchSource,
    on_event: DispatchEventHook | None = None,
) -> DeterministicDispatcher:
    return DeterministicDispatcher(
        (
            DispatchRule(
                rule_id=f"{source.value}:{index}",
                operation=operation,
                target=target,
                sources=frozenset({source}),
            )
            for index, (operation, target) in enumerate(sorted(operations.items()))
        ),
        on_event=on_event,
    )
