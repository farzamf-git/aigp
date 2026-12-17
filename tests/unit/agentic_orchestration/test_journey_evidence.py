"""Delegation, verification, and termination evidence hooks."""

from __future__ import annotations

import pytest

from agentic_harness.execution.orchestration import (
    PhaseGraph,
    SequentialExecutor,
    Step,
    StepExecutionContext,
)


class _Runner:
    def __init__(self, order):
        self.order = order

    async def run_step(self, step_id):
        self.order.append(f"run:{step_id}")


def _context() -> StepExecutionContext:
    return StepExecutionContext(
        journey_id="jrn_opaque",
        principal_ref="ref_principal",
        authority_ref="ref_authority",
        authority_version=2,
        target_ref="ref_target",
    )


def _graph() -> PhaseGraph:
    return PhaseGraph(
        (
            Step("delegate", "delegate", lambda _record: True),
            Step("verify", "verify", lambda _record: True, terminal=True),
        )
    )


async def test_orchestration_authorizes_before_delegation_and_emits_termination() -> None:
    order = []
    events = []

    def authorize(step, _context):
        order.append(f"authorize:{step}")

    def observe(event, **fields):
        order.append(
            f"event:{event}:{fields['status']}" if "status" in fields else f"event:{event}"
        )
        events.append((event, fields))

    await SequentialExecutor(
        _graph(),
        _Runner(order),
        authorize_step=authorize,
        context=_context(),
        on_event=observe,
    ).run()

    assert order[:3] == [
        "authorize:delegate",
        "event:orchestration.delegation:started",
        "run:delegate",
    ]
    assert any(event == "orchestration.verification" for event, _ in events)
    assert events[-1][0] == "orchestration.termination"
    assert events[-1][1]["journey_id"] == "jrn_opaque"
    assert events[-1][1]["reason"] == "sequential_complete"


async def test_denied_step_emits_no_delegation_and_never_runs() -> None:
    order = []
    events = []

    def deny(*_args):
        raise PermissionError("denied")

    with pytest.raises(PermissionError):
        await SequentialExecutor(
            _graph(),
            _Runner(order),
            authorize_step=deny,
            context=_context(),
            on_event=lambda event, **fields: events.append((event, fields)),
        ).run()

    assert order == []
    assert events == []
