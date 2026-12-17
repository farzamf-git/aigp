"""Bounded, content-free evidence events for evaluation lifecycle changes."""

from __future__ import annotations

from uuid import uuid4

from agentic_harness.shared.contracts import EvidenceEnvelope, SafeReference, TelemetrySink


class EvaluationEvidence:
    """Publish evaluation lifecycle evidence independently of any backend."""

    def __init__(
        self,
        sink: TelemetrySink | None = None,
        *,
        producer: str = "agentic.evaluation",
    ) -> None:
        self._sink = sink
        self._producer = producer

    def run_started(
        self,
        *,
        evaluator_count: int,
        references: tuple[SafeReference, ...] = (),
    ) -> EvidenceEnvelope:
        return self._event(
            "evaluation.run.started",
            attributes={"evaluator_count": evaluator_count},
            references=references,
        )

    def result(
        self,
        *,
        evaluator: str,
        passed: bool,
        score_count: int,
        errored: bool,
        references: tuple[SafeReference, ...] = (),
    ) -> EvidenceEnvelope:
        return self._event(
            "evaluation.result",
            attributes={
                "evaluator": evaluator,
                "passed": passed,
                "score_count": score_count,
                "errored": errored,
            },
            references=references,
        )

    def run_completed(
        self,
        *,
        passed: int,
        failed: int,
        budget_passed: bool | None,
        references: tuple[SafeReference, ...] = (),
    ) -> EvidenceEnvelope:
        return self._event(
            "evaluation.run.completed",
            attributes={
                "passed": passed,
                "failed": failed,
                "budget_checked": budget_passed is not None,
                "budget_passed": budget_passed,
            },
            references=references,
        )

    def _event(
        self,
        event_type: str,
        *,
        attributes: dict[str, str | int | bool | None],
        references: tuple[SafeReference, ...],
    ) -> EvidenceEnvelope:
        envelope = EvidenceEnvelope.from_mapping(
            event_id=f"evaluation-{uuid4().hex}",
            event_type=event_type,
            producer=self._producer,
            attributes=attributes,
            references=references,
        )
        if self._sink is not None:
            try:
                self._sink.event(envelope)
            except Exception:  # noqa: BLE001 - telemetry cannot alter evaluation.
                pass
        return envelope
