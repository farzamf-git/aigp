from __future__ import annotations

import pytest

from agentic_harness.execution.durable import DurableEngine
from agentic_harness.execution.durable.temporal.client import (
    TEMPORAL_CONTINUATION_MEMO_KEY,
    continuation_memo,
)
from agentic_harness.shared.observability import (
    IdentityEvidence,
    JourneyContext,
    JourneyContinuation,
    SpanContextReference,
)


class _Store:
    def __init__(self) -> None:
        self.completed: set[str] = set()

    def completed_steps(self, _run_id):
        return set(self.completed)

    def checkpoint(self, _run_id, step):
        self.completed.add(step)

    def record_attempt(self, *_args):
        return 1

    def mark_dead_letter(self, *_args):
        return None

    def should_skip(self, *_args):
        return False


class _Runner:
    async def run_step(self, _run_id, _step):
        return None


class _ContinuationStore:
    def __init__(self, continuation: JourneyContinuation | None) -> None:
        self.continuation = continuation
        self.cleared = False

    def load(self, _run_id):
        return self.continuation

    def save(self, _run_id, continuation):
        self.continuation = continuation

    def clear(self, _run_id):
        self.cleared = True


async def test_resume_links_journey_but_reloads_authority_independently() -> None:
    continuation = JourneyContinuation.from_journey(
        JourneyContext(journey_id="jrn-1", attempt=1),
        continuation_ref="checkpoint-1",
        predecessor=SpanContextReference(
            trace_id="1" * 32,
            span_id="2" * 16,
        ),
    )
    continuation_store = _ContinuationStore(continuation)
    versions = iter((1, 2))
    authorized = []
    evidence = []
    engine = DurableEngine(
        _Runner(),
        _Store(),
        ("decide",),
        continuation_store=continuation_store,
        identity_evidence_provider=lambda _run_id: IdentityEvidence(
            authority_ref="authority-1",
            authority_version=next(versions),
        ),
        authorize_step=lambda _run, _step, identity: authorized.append(identity.authority_version),
        evidence_sink=evidence.append,
    )

    await engine.run("run-1")

    assert authorized == [2]
    assert evidence[0].event == "durable.run.resumed"
    assert evidence[0].journey.attempt == 2
    assert evidence[0].links[0].context.trace_id == "1" * 32
    assert continuation_store.cleared is True
    serialized = continuation.model_dump()
    assert not any(
        fragment in key
        for key in serialized
        for fragment in ("token", "credential", "authority", "identity")
    )


async def test_failed_step_persists_only_opaque_correlation_continuation() -> None:
    class _FailingRunner:
        async def run_step(self, _run_id, _step):
            raise RuntimeError("boom")

    continuation_store = _ContinuationStore(None)
    engine = DurableEngine(
        _FailingRunner(),
        _Store(),
        ("step with spaces",),
        max_attempts=2,
        journey_provider=lambda _run_id: JourneyContext(journey_id="jrn-1"),
        continuation_store=continuation_store,
    )

    with pytest.raises(RuntimeError, match="boom"):
        await engine.run("sensitive-run-reference")

    continuation = continuation_store.continuation
    assert continuation is not None
    assert continuation.phase == "step-with-spaces"
    assert "sensitive-run-reference" not in continuation.continuation_ref
    serialized = continuation.model_dump()
    assert not any(
        fragment in key
        for key in serialized
        for fragment in ("token", "credential", "authority", "identity")
    )


def test_temporal_memo_contains_only_whitelisted_continuation_fields() -> None:
    continuation = JourneyContinuation.from_journey(
        JourneyContext(journey_id="jrn-1"),
        continuation_ref="checkpoint-1",
        predecessor=SpanContextReference(
            trace_id="1" * 32,
            span_id="2" * 16,
        ),
    )

    memo = continuation_memo(continuation)

    payload = memo[TEMPORAL_CONTINUATION_MEMO_KEY]
    assert payload["journey_id"] == "jrn-1"
    assert payload["predecessor"]["trace_id"] == "1" * 32
    assert not any(
        fragment in key
        for key in payload
        for fragment in ("token", "credential", "authority", "identity")
    )
