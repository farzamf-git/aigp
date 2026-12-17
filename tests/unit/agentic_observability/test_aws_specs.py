"""Declarative AWS observability specification tests."""

from __future__ import annotations

import pytest
from pydantic import ValidationError

from agentic_harness.shared.observability import (
    ApplicationSignalsSpec,
    AwsDestinationKind,
    AwsDestinationOwnership,
    AwsDestinationSpec,
    AwsObservabilityTopologySpec,
    AwsTelemetrySignal,
    LogGroupClass,
    LogGroupOwnership,
    LogGroupRole,
    LogGroupSpec,
    LogRetentionDays,
    ServiceLevelIndicatorKind,
    ServiceLevelObjectiveSpec,
    TransactionSearchSpec,
)


def test_aws_topology_is_reference_only_and_composable() -> None:
    topology = AwsObservabilityTopologySpec(
        destinations=(
            AwsDestinationSpec(
                destination_id="cloudwatch.primary",
                kind=AwsDestinationKind.CLOUDWATCH_LOGS,
                signals=frozenset({AwsTelemetrySignal.LOGS}),
                ownership=AwsDestinationOwnership.APPLICATION,
                region_ref="deployment.region",
                kms_key_ref="config.observability_kms_key_arn",
            ),
        ),
        log_groups=(
            LogGroupSpec(
                role=LogGroupRole.APPLICATION,
                name="/agentic/example/production/application",
                ownership=LogGroupOwnership.APPLICATION,
                retention_days=LogRetentionDays.NINETY,
                kms_key_ref="config.observability_kms_key_arn",
                field_indexes=("journey_id", "principal_ref", "decision_ref"),
                deletion_protection=True,
            ),
        ),
        transaction_search=TransactionSearchSpec(enabled=True),
        application_signals=ApplicationSignalsSpec(enabled=True),
    )

    assert topology.log_groups[0].log_class is LogGroupClass.STANDARD
    assert topology.transaction_search is not None
    assert topology.transaction_search.spans_log_group_name == "aws/spans"
    assert "boto" not in repr(topology).lower()


def test_non_standard_log_group_rejects_field_indexes() -> None:
    with pytest.raises(ValidationError, match="Standard"):
        LogGroupSpec(
            role=LogGroupRole.EVALUATION,
            name="/agentic/example/evaluation",
            ownership=LogGroupOwnership.APPLICATION,
            log_class=LogGroupClass.INFREQUENT_ACCESS,
            field_indexes=("journey_id",),
        )


def test_disabled_managed_capabilities_require_zero_or_false_dependents() -> None:
    with pytest.raises(ValidationError, match="zero ingestion"):
        TransactionSearchSpec(enabled=False)

    with pytest.raises(ValidationError, match="cannot enable dependent"):
        ApplicationSignalsSpec(enabled=False)

    assert (
        TransactionSearchSpec(
            enabled=False,
            recorded_span_ingestion_ratio=0.0,
            trace_summary_index_ratio=0.0,
        ).enabled
        is False
    )
    assert (
        ApplicationSignalsSpec(
            enabled=False,
            service_map_enabled=False,
            runtime_metrics_enabled=False,
            trace_correlation_enabled=False,
        ).enabled
        is False
    )


def test_application_signals_slo_validation() -> None:
    latency = ServiceLevelObjectiveSpec(
        objective_id="checkout.latency",
        service_ref="service.checkout",
        indicator=ServiceLevelIndicatorKind.LATENCY,
        attainment_goal=99.0,
        warning_threshold=98.0,
        latency_threshold_ms=500,
    )
    spec = ApplicationSignalsSpec(enabled=True, slo_specs=(latency,))

    assert spec.slo_specs == (latency,)
    with pytest.raises(ValidationError, match="latency_threshold_ms"):
        ServiceLevelObjectiveSpec(
            objective_id="bad.latency",
            service_ref="service.bad",
            indicator=ServiceLevelIndicatorKind.LATENCY,
            attainment_goal=99.0,
        )


def test_topology_rejects_duplicate_log_groups_and_destinations() -> None:
    destination = AwsDestinationSpec(
        destination_id="logs",
        kind=AwsDestinationKind.CLOUDWATCH_LOGS,
        signals=frozenset({AwsTelemetrySignal.LOGS}),
        ownership=AwsDestinationOwnership.APPLICATION,
    )
    group = LogGroupSpec(
        role=LogGroupRole.APPLICATION,
        name="/agentic/example/application",
        ownership=LogGroupOwnership.APPLICATION,
    )

    with pytest.raises(ValidationError, match="destination_id"):
        AwsObservabilityTopologySpec(destinations=(destination, destination))
    with pytest.raises(ValidationError, match="log group names"):
        AwsObservabilityTopologySpec(log_groups=(group, group))
