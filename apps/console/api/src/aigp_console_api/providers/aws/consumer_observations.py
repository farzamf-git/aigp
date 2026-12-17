"""Measured application operations; no inference from AWS infrastructure state."""
from __future__ import annotations

from aigp_console_api.enterprise_insights_contracts import (
    ConsumerHealthObservation,
    ConsumerOperationalEvidence,
    ConsumerOperationalMetric,
)
from aigp_console_api.providers.aws.consumer_projection import (
    ConsumerProjectionReader,
    HealthPayload,
    MetricPayload,
)


class ConsumerObservationsProvider:
    def __init__(self, reader):
        self.reader = reader

    def query(self, *, application_ref, environment, limit=250):
        rows, truncated = self.reader.query(application_ref=application_ref, environment=environment, limit=limit)
        stamp = self.reader.now()
        metrics, health = [], []
        for row in rows:
            common = dict(resource_ref=row.resource_ref, application_ref=application_ref,
                canonical_application_ref=row.application_ref, environment=environment, authority_scope_ref=row.scope_ref,
                observed_at=row.observed_at, expires_at=row.expires_at, source=row.source,
                evidence_class=row.evidence_class, billing_class=row.billing_class,
                status="fresh" if row.expires_at > stamp else "stale", release_ref=row.release_ref)
            if isinstance(row.payload, MetricPayload):
                metrics.append(ConsumerOperationalMetric(measurement_ref=row.event_ref,
                    **row.payload.model_dump(), **common, coverage="partial" if truncated else "complete"))
            elif isinstance(row.payload, HealthPayload):
                health.append(ConsumerHealthObservation(observation_ref=row.event_ref,
                    health=row.payload.status, reason_code=row.payload.reason_code, **common))
        return ConsumerOperationalEvidence(application_ref=application_ref, environment=environment,
            metrics=tuple(metrics), health=tuple(health), source="aws:approved-consumer-projection", truncated=truncated)


def factory():
    from aigp_console_api.providers.aws.platform_onboarding import load_configuration
    configuration = load_configuration()
    return ConsumerObservationsProvider(ConsumerProjectionReader(
        configuration.consumer_projection_bindings,
        retention_seconds=configuration.consumer_observation_retention_seconds,
    ))
