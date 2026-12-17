"""Compatibility engine over the ownership-based Durable coordinator seams.

This is the durable-execution *pattern* without an external server: a run is an
ordered sequence of steps, each checkpointed after it succeeds. On a
re-invocation (after a crash/timeout) the engine reads the persisted completed
set and **skips** those steps, resuming from the next one instead of restarting
from the top (and re-charging expensive work like LLM calls). A per-run retry
budget parks a repeatedly-failing run as dead-letter rather than retrying forever.

It is deliberately workload-agnostic. The caller supplies, as injected seams:

- a :class:`StepRunner` — runs one named step for a run id (the workload; it never
  imports this engine),
- a :class:`CheckpointStore` — the persistence seam (which steps are done, the
  attempt counter, dead-letter marking, and an optional per-step skip),
- a transition provider owned by Orchestration (or legacy ``steps`` adapter),
- observability hooks (an ``agentic_harness.shared.observability`` instrumentation is used by
  default, so a run is traced/logged out of the box; a caller may inject its own).

Nothing here is specific to any application's records, statuses, or phases —
those live in the caller's ``CheckpointStore``/``StepRunner`` implementations.
"""

from __future__ import annotations

import hashlib
import logging
import re
from collections.abc import Sequence
from contextlib import ExitStack, nullcontext
from typing import Any

from agentic_harness.execution.durable.contracts import ReuseKind
from agentic_harness.execution.durable.errors import DeadLetteredError
from agentic_harness.execution.durable.integrations import (
    AuthorityGate,
    CheckpointStore,
    ContinuationStore,
    DurableEvidenceSink,
    IdentityEvidenceProvider,
    JourneyProvider,
    ReuseProvider,
    SpanContextProvider,
    StepAuthorityValidator,
    StepRunner,
    TransitionProvider,
)
from agentic_harness.execution.durable.replay import (
    PermitAllAuthorityGate,
    SequenceTransitionProvider,
)
from agentic_harness.shared.observability import (
    CanonicalEvidence,
    IdentityEvidence,
    JourneyContext,
    JourneyContinuation,
    current_journey,
    identity_evidence_scope,
    journey_scope,
)

logger = logging.getLogger(__name__)
_PHASE_SANITIZER = re.compile(r"[^A-Za-z0-9_.:/-]+")


class DurableEngine:
    """Drive a :class:`StepRunner` over an ordered step sequence, durably.

    Parameters
    ----------
    step_runner / store:
        The injected workload + persistence seams.
    steps / transition_provider:
        ``transition_provider`` is the preferred Orchestration-owned seam.
        ``steps`` remains a compatibility adapter for existing consumers.
    max_attempts:
        Per-run retry budget; on the ``max_attempts``-th failure of any step the
        run is dead-lettered (via the store) and :meth:`run` stops.
    resume:
        When True (default), honor persisted checkpoints and resume; when False,
        re-run every step (idempotency still guarded by the workload/store).
    instrumentation:
        Optional ``agentic_harness.shared.observability`` instrumentation; defaults to one scoped
        ``"agentic_harness.execution.durable"`` so a run emits a span + events out of the box.
    raise_on_dead_letter:
        When True, raise :class:`DeadLetteredError` after marking dead-letter;
        default False (mark + stop, matching a park-for-review flow).
    """

    def __init__(
        self,
        step_runner: StepRunner,
        store: CheckpointStore,
        steps: Sequence[str] | None = None,
        *,
        transition_provider: TransitionProvider | None = None,
        max_attempts: int = 3,
        resume: bool = True,
        instrumentation: Any | None = None,
        raise_on_dead_letter: bool = False,
        identity_evidence_provider: IdentityEvidenceProvider | None = None,
        authorize_step: StepAuthorityValidator | None = None,
        journey_provider: JourneyProvider | None = None,
        continuation_store: ContinuationStore | None = None,
        span_context_provider: SpanContextProvider | None = None,
        evidence_sink: DurableEvidenceSink | None = None,
        authority_gate: AuthorityGate | None = None,
        reuse_provider: ReuseProvider | None = None,
    ) -> None:
        if transition_provider is None and steps is None:
            raise ValueError("transition_provider is required when steps are omitted")
        self._runner = step_runner
        self._store = store
        self._transitions = transition_provider or SequenceTransitionProvider(steps or ())
        self._max_attempts = max_attempts
        self._resume = resume
        self._instrumentation = instrumentation
        self._raise_on_dead_letter = raise_on_dead_letter
        self._identity_evidence_provider = identity_evidence_provider
        self._authorize_step = authorize_step
        self._journey_provider = journey_provider
        self._continuation_store = continuation_store
        self._span_context_provider = span_context_provider
        self._evidence_sink = evidence_sink
        self._authority_gate = authority_gate or PermitAllAuthorityGate()
        self._reuse_provider = reuse_provider

    def _next_step(self, run_id: str, completed: set[str]) -> str | None:
        return self._transitions.next_step(run_id, frozenset(completed))

    def _span(self, name: str, **attrs: Any):
        inst = self._instrumentation
        if inst is None:
            try:
                from agentic_harness.shared.observability import instrumentation

                inst = self._instrumentation = instrumentation("agentic_harness.execution.durable")
            except Exception:  # noqa: BLE001 - telemetry must never break a run
                return nullcontext()
        try:
            return inst.span(name, attributes=attrs)
        except Exception:  # noqa: BLE001
            return nullcontext()

    def _event(self, name: str, **attrs: Any) -> None:
        inst = self._instrumentation
        if inst is None:
            return
        try:
            inst.event(name, attributes=attrs)
        except Exception:  # noqa: BLE001
            pass

    async def run(self, run_id: str) -> None:
        """Run (or resume) the durable step sequence for ``run_id``.

        Resumes from the first not-yet-completed step. On a step failure within
        the retry budget, the exception propagates so the caller (worker/retry)
        re-invokes and the engine resumes from that step; past the budget the run
        is dead-lettered and :meth:`run` returns (or raises when configured).
        """
        completed = set(self._store.completed_steps(run_id)) if self._resume else set()
        self._authority_gate.before_start(run_id)
        for completed_step in sorted(completed):
            self._authority_gate.before_reuse(
                run_id,
                completed_step,
                ReuseKind.COMPLETED,
            )
        continuation = self._continuation_store.load(run_id) if self._continuation_store else None
        journey = self._resolve_journey(run_id, continuation)
        evidence = self._evidence(run_id)
        links = tuple(
            link for link in (continuation.span_link() if continuation else None,) if link
        )
        with ExitStack() as stack:
            stack.enter_context(identity_evidence_scope(evidence))
            if journey is not None:
                stack.enter_context(journey_scope(journey))
            stack.enter_context(
                self._span(
                    "durable_run",
                    run_id=run_id,
                    journey_id=journey.journey_id if journey else "",
                    resumed=continuation is not None,
                    linked=bool(links),
                )
            )
            self._emit_evidence(
                "durable.run.resumed" if continuation else "durable.run.started",
                journey=journey,
                identity=evidence,
                links=links,
                attributes={"durable.completed.count": len(completed)},
            )
            self._event(
                "durable_run_start",
                run_id=run_id,
                resuming_from=self._next_step(run_id, completed) or "",
                already_completed=len(completed),
            )
            while True:
                step = self._next_step(run_id, completed)
                if step is None:
                    break
                if step in completed:
                    raise RuntimeError("transition provider returned an already completed step")
                ok = await self._run_step(run_id, step, journey=journey)
                if not ok:
                    return  # dead-lettered; stop
                completed.add(step)
            self._authority_gate.before_completion(run_id)
            if self._continuation_store is not None:
                self._continuation_store.clear(run_id)
            self._event("durable_run_complete", run_id=run_id, completed=len(completed))
            self._emit_evidence(
                "durable.run.completed",
                journey=journey,
                identity=evidence,
                attributes={"durable.completed.count": len(completed)},
            )

    async def _run_step(
        self,
        run_id: str,
        step: str,
        *,
        journey: JourneyContext | None = None,
    ) -> bool:
        """Run one step with the retry budget; checkpoint on success.

        Returns True on success (or an intentional skip); False when the run was
        dead-lettered (and not configured to raise).
        """
        evidence = self._evidence(run_id)
        if self._authorize_step is not None:
            self._authorize_step(run_id, step, evidence)
        attempts = 1
        self._authority_gate.before_step(run_id, step, attempts)
        self._emit_evidence(
            "durable.step.authorized",
            journey=journey,
            identity=evidence,
            attributes={"durable.step": step},
        )
        if self._store.should_skip(run_id, step):
            self._authority_gate.before_reuse(
                run_id,
                step,
                ReuseKind.SKIP,
            )
            self._store.checkpoint(run_id, step)
            return True
        if self._reuse_provider is not None:
            reuse = self._reuse_provider.evaluate(run_id, step, attempts)
            if reuse.kind != ReuseKind.NONE:
                self._authority_gate.before_reuse(
                    run_id,
                    step,
                    reuse.kind,
                )
                self._store.checkpoint(run_id, step)
                return True
        try:
            with identity_evidence_scope(evidence):
                await self._runner.run_step(run_id, step)
            self._store.checkpoint(run_id, step)
            self._event("durable_step_complete", run_id=run_id, step=step)
            self._emit_evidence(
                "durable.step.completed",
                journey=journey,
                identity=evidence,
                attributes={"durable.step": step},
            )
            return True
        except Exception as exc:  # noqa: BLE001 - checkpoint/dead-letter, don't crash the caller
            attempts = self._store.record_attempt(run_id, step, f"{exc}")
            self._save_continuation(run_id, step, attempts, journey)
            if attempts >= self._max_attempts:
                reason = f"step {step!r} failed {attempts} time(s): {exc}"
                self._store.mark_dead_letter(run_id, step, reason)
                self._event("durable_dead_letter", run_id=run_id, step=step, attempts=attempts)
                self._emit_evidence(
                    "durable.run.dead_lettered",
                    journey=journey,
                    identity=evidence,
                    outcome="dead_lettered",
                    attributes={"durable.step": step, "durable.attempt": attempts},
                )
                if self._raise_on_dead_letter:
                    raise DeadLetteredError(step, reason) from exc
                return False
            # Budget remains: re-raise so the outer caller re-invokes and the
            # engine resumes from THIS step (earlier ones are checkpointed).
            self._event(
                "durable_step_failed_will_retry", run_id=run_id, step=step, attempts=attempts
            )
            self._emit_evidence(
                "durable.run.suspended",
                journey=journey,
                identity=evidence,
                outcome="retry",
                attributes={"durable.step": step, "durable.attempt": attempts},
            )
            raise

    def _evidence(self, run_id: str) -> IdentityEvidence | None:
        """Resolve current authority evidence on every resume/activity boundary."""

        return (
            self._identity_evidence_provider(run_id)
            if self._identity_evidence_provider is not None
            else None
        )

    def _resolve_journey(
        self,
        run_id: str,
        continuation: JourneyContinuation | None,
    ) -> JourneyContext | None:
        if continuation is not None:
            return continuation.resume()
        if self._journey_provider is not None:
            return self._journey_provider(run_id)
        return current_journey()

    def _save_continuation(
        self,
        run_id: str,
        step: str,
        attempt: int,
        journey: JourneyContext | None,
    ) -> None:
        if self._continuation_store is None or journey is None:
            return
        predecessor = self._span_context_provider() if self._span_context_provider else None
        phase = _PHASE_SANITIZER.sub("-", step).strip("-")[:128] or "step"
        continuation_digest = hashlib.sha256(f"{run_id}\0{step}\0{attempt}".encode()).hexdigest()[
            :32
        ]
        continuation = JourneyContinuation.from_journey(
            journey.with_updates(phase=phase, attempt=max(journey.attempt, attempt)),
            continuation_ref=f"durable:{continuation_digest}",
            predecessor=predecessor,
        )
        self._continuation_store.save(run_id, continuation)

    def _emit_evidence(
        self,
        event: str,
        *,
        journey: JourneyContext | None,
        identity: IdentityEvidence | None,
        links: tuple[Any, ...] = (),
        outcome: str | None = None,
        attributes: dict[str, Any] | None = None,
    ) -> None:
        if self._evidence_sink is None or journey is None:
            return
        try:
            self._evidence_sink(
                CanonicalEvidence(
                    event=event,
                    journey=journey,
                    identity=identity,
                    links=links,
                    outcome=outcome,
                    attributes=dict(attributes or {}),
                )
            )
        except Exception:  # noqa: BLE001 - evidence must not break execution
            return
