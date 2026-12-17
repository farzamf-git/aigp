"""Content-free operational summaries over the exact approved consumer feed."""

from __future__ import annotations

from aigp_console_api.operations_contracts import ResourceLog, ResourceTelemetry, TraceSpan
from aigp_console_api.providers.aws.consumer_projection import (
    ConsumerProjectionReader,
    HealthPayload,
    TracePayload,
)


class ConsumerTelemetryProvider:
    def __init__(self, reader):
        self.reader = reader

    def select_resource(self, *, application_ref, environment, resource_refs):
        """Choose only a persisted reference in this exact approved workspace."""
        if environment is None:
            raise ValueError("Consumer telemetry requires an exact environment")
        bindings = self.reader.approved(application_ref, environment)
        allowed = {ref for binding in bindings for ref in binding.resource_refs}
        return next((ref for ref in resource_refs if ref in allowed), None)

    def query(self, *, resource_ref, application_ref, environment, limit=100):
        if environment is None:
            raise ValueError("Consumer telemetry requires an exact environment")
        rows, truncated = self.reader.query(
            application_ref=application_ref, environment=environment,
            resource_ref=resource_ref, limit=limit,
        )
        rows = tuple(row for row in rows if row.resource_ref == resource_ref)
        stamp = self.reader.now()
        spans = tuple(TraceSpan(
            trace_ref=row.payload.trace_ref, span_ref=row.payload.span_ref,
            parent_span_ref=row.payload.parent_span_ref, resource_ref=resource_ref,
            application_ref=application_ref, environment=environment,
            operation=row.payload.operation, started_at=row.payload.started_at,
            ended_at=row.payload.ended_at, status=row.payload.status, source=row.source,
            evidence_refs=(row.event_ref, *(() if row.release_ref is None else (row.release_ref,))),
        ) for row in rows if isinstance(row.payload, TracePayload))[:100]
        # No consumer free-text log is admitted. These summaries are generated
        # solely from closed status enums, with lineage refs beside the message.
        logs = tuple(ResourceLog(
            log_ref=row.event_ref, resource_ref=resource_ref, application_ref=application_ref,
            environment=environment, observed_at=row.observed_at,
            severity="info" if row.payload.status == "healthy" else "warning",
            message=f"Observed application health: {row.payload.status}.",
            source=row.source, redacted=True,
            evidence_refs=(row.event_ref, *(() if row.release_ref is None else (row.release_ref,))),
        ) for row in rows if isinstance(row.payload, HealthPayload) and row.expires_at > stamp)[:100]
        historical = any(isinstance(row.payload, TracePayload) and row.expires_at <= stamp for row in rows)
        return ResourceTelemetry(
            resource_ref=resource_ref, application_ref=application_ref, environment=environment,
            source="aws:approved-consumer-projection", observed_at=self.reader.now(),
            spans=spans, logs=logs, trace_status="available" if spans else "unavailable",
            log_status="available" if logs else "unavailable",
            reason="Generated health-event summaries, not raw CloudWatch logs. " + (
                    "Content-free approved consumer evidence; bounded query is partial."
                    if truncated else
                    "Retained measured trace history; original timestamps remain unchanged and do not prove current health."
                    if historical else
                    "Content-free approved consumer evidence; no request, response, token, or document bodies."),
        )


def factory():
    from aigp_console_api.providers.aws.platform_onboarding import load_configuration
    configuration = load_configuration()
    return ConsumerTelemetryProvider(ConsumerProjectionReader(
        configuration.consumer_projection_bindings,
        retention_seconds=configuration.consumer_observation_retention_seconds,
    ))
