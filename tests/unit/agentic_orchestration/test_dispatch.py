"""Known intents bypass classifiers without bypassing target allowlists."""

import pytest

from agentic_harness.execution.orchestration import (
    DeterministicDispatcher,
    DispatchRequest,
    DispatchRule,
    DispatchSource,
)


def _dispatcher(events=None):
    return DeterministicDispatcher(
        [
            DispatchRule(
                rule_id="submit-v1",
                operation="consumer.application.submit",
                target="consumer-supervisor",
                sources=frozenset({DispatchSource.API_OPERATION, DispatchSource.MCP_TOOL}),
            )
        ],
        on_event=(lambda event, **fields: events.append((event, fields)))
        if events is not None
        else None,
    )


def test_declared_api_operation_bypasses_classifier() -> None:
    events = []
    decision = _dispatcher(events).dispatch(
        DispatchRequest(
            operation="consumer.application.submit",
            source=DispatchSource.API_OPERATION,
            allowed_targets=("consumer-supervisor",),
        )
    )
    assert decision is not None
    assert decision.target == "consumer-supervisor"
    assert decision.classifier_bypassed is True
    assert events[-1][1]["reason"] == "declared-intent"


def test_free_form_has_no_deterministic_opinion() -> None:
    assert (
        _dispatcher().dispatch(
            DispatchRequest(
                operation="unclassified",
                source=DispatchSource.FREE_FORM,
            )
        )
        is None
    )


def test_allowlist_is_enforced_before_dispatch() -> None:
    with pytest.raises(PermissionError, match="not allowed"):
        _dispatcher().dispatch(
            DispatchRequest(
                operation="consumer.application.submit",
                source=DispatchSource.MCP_TOOL,
                allowed_targets=("other-agent",),
            )
        )
