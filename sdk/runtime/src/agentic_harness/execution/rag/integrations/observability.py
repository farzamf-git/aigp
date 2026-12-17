"""Content-free RAG telemetry through the shared Instrumentation API."""

from __future__ import annotations

from contextlib import nullcontext
from time import perf_counter
from typing import Any, Protocol, runtime_checkable

from agentic_harness.execution.rag.contracts import (
    DocumentContentRequest,
    DocumentContentResult,
    RAGToolRequest,
    RAGToolResult,
    TrustedRetrievalScope,
)
from agentic_harness.shared.observability import (
    EventDefinition,
    EventSeverity,
    Instrumentation,
    MetricDefinition,
    MetricKind,
    OperationDefinition,
    OperationKind,
    SpanRole,
    instrumentation,
)

_OPERATIONS = MetricDefinition(
    name="agentic.rag.operations",
    kind=MetricKind.COUNTER,
    description="Governed RAG operations.",
    unit="{operation}",
    allowed_dimensions=frozenset({"rag.operation", "rag.outcome"}),
)
_DURATION = MetricDefinition(
    name="agentic.rag.duration",
    kind=MetricKind.HISTOGRAM,
    description="Governed RAG operation duration.",
    unit="ms",
    allowed_dimensions=frozenset({"rag.operation", "rag.outcome"}),
)
_EVIDENCE_ITEMS = MetricDefinition(
    name="agentic.rag.evidence.items",
    kind=MetricKind.HISTOGRAM,
    description="Released evidence item count.",
    unit="{item}",
    allowed_dimensions=frozenset({"rag.operation", "rag.outcome"}),
)


@runtime_checkable
class RAGOperations(Protocol):
    """Structural surface implemented by ``RAGService`` and wrappers."""

    def retrieve(
        self,
        request: RAGToolRequest,
        scope: TrustedRetrievalScope,
    ) -> RAGToolResult: ...

    def get_document_content(
        self,
        request: DocumentContentRequest,
        scope: TrustedRetrievalScope,
    ) -> DocumentContentResult: ...


class InstrumentedRAGService:
    """Trace RAG tool boundaries without recording queries or retrieved content."""

    def __init__(
        self,
        service: RAGOperations,
        *,
        instrumentation_instance: Instrumentation | None = None,
    ) -> None:
        self._service = service
        self._instrumentation = instrumentation_instance or rag_instrumentation()

    def retrieve(
        self,
        request: RAGToolRequest,
        scope: TrustedRetrievalScope,
    ) -> RAGToolResult:
        operation = "knowledge.retrieve"
        started = perf_counter()
        attributes = {
            "rag.operation": operation,
            "rag.corpus.alias": scope.effective_corpus_alias,
            "rag.strategy": scope.effective_strategy.value,
            "rag.requested_results": request.requested_results or scope.max_results,
        }
        with self._span(operation, attributes):
            try:
                result = self._service.retrieve(request, scope)
            except Exception as exc:
                self._record_failure(operation, started, exc)
                raise
            evidence_set = result.evidence_set
            outcome = "abstained" if evidence_set.abstention is not None else "released"
            event_attributes: dict[str, Any] = {
                "rag.operation": operation,
                "rag.outcome": outcome,
                "rag.cache.hit": evidence_set.cache_hit,
                "rag.evidence.count": len(evidence_set.items),
                "rag.revision.ref": evidence_set.revision_id,
            }
            if evidence_set.abstention is not None:
                event_attributes["rag.abstention.code"] = evidence_set.abstention.code.value
            self._record_success(
                operation,
                outcome,
                started,
                event_attributes,
                evidence_count=len(evidence_set.items),
            )
            return result

    def get_document_content(
        self,
        request: DocumentContentRequest,
        scope: TrustedRetrievalScope,
    ) -> DocumentContentResult:
        operation = "knowledge.get_document_content"
        started = perf_counter()
        attributes = {
            "rag.operation": operation,
            "rag.corpus.alias": scope.effective_corpus_alias,
            "rag.max_characters": request.max_characters,
        }
        with self._span(operation, attributes):
            try:
                result = self._service.get_document_content(request, scope)
            except Exception as exc:
                self._record_failure(operation, started, exc)
                raise
            self._record_success(
                operation,
                "released",
                started,
                {
                    "rag.operation": operation,
                    "rag.outcome": "released",
                    "rag.revision.ref": result.revision_id,
                },
                evidence_count=1,
            )
            return result

    def _span(self, operation: str, attributes: dict[str, Any]):
        try:
            return self._instrumentation.operation(
                OperationDefinition(
                    name=f"agentic.rag.{operation}",
                    kind=OperationKind.TOOL,
                    span_role=SpanRole.INTERNAL,
                    tool_name=operation,
                ),
                attributes=attributes,
            )
        except Exception:
            return nullcontext()

    def _record_success(
        self,
        operation: str,
        outcome: str,
        started: float,
        event_attributes: dict[str, Any],
        *,
        evidence_count: int,
    ) -> None:
        self._event("agentic.rag.completed", event_attributes)
        metric_attributes = {"rag.operation": operation, "rag.outcome": outcome}
        self._instrumentation.counter(_OPERATIONS, attributes=metric_attributes)
        self._instrumentation.histogram(
            _DURATION,
            (perf_counter() - started) * 1_000,
            attributes=metric_attributes,
        )
        self._instrumentation.histogram(
            _EVIDENCE_ITEMS,
            evidence_count,
            attributes=metric_attributes,
        )

    def _record_failure(self, operation: str, started: float, exc: Exception) -> None:
        attributes = {
            "rag.operation": operation,
            "rag.outcome": "failed",
            "error.type": type(exc).__name__,
        }
        self._event("agentic.rag.failed", attributes, severity=EventSeverity.ERROR)
        self._instrumentation.counter(_OPERATIONS, attributes=attributes)
        self._instrumentation.histogram(
            _DURATION,
            (perf_counter() - started) * 1_000,
            attributes=attributes,
        )

    def _event(
        self,
        name: str,
        attributes: dict[str, Any],
        *,
        severity: EventSeverity = EventSeverity.INFO,
    ) -> None:
        self._instrumentation.event(
            EventDefinition(name=name, severity=severity),
            attributes=attributes,
        )


def rag_instrumentation() -> Instrumentation:
    """Create the exporter-neutral RAG instrumentation scope."""

    return instrumentation("agentic_harness.execution.rag", "0.1.0")


__all__ = ["InstrumentedRAGService", "RAGOperations", "rag_instrumentation"]
