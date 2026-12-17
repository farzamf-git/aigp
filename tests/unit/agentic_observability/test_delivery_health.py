"""Exporter delivery-health evidence tests."""

from __future__ import annotations

from datetime import UTC, datetime, timedelta

import pytest
from pydantic import ValidationError

from agentic_harness.shared.observability import (
    TelemetryDeliveryObservation,
    TelemetryDeliveryProfile,
    TelemetryDeliveryRequirement,
    TelemetryDeliveryStatus,
    evaluate_telemetry_delivery,
)

START = datetime(2026, 10, 7, 1, 0, tzinfo=UTC)
END = START + timedelta(minutes=5)
REQUIREMENT = TelemetryDeliveryRequirement(
    component="hitl-release-worker",
    signal="traces",
    provider="aws.xray",
)


def _observation(
    status: TelemetryDeliveryStatus = TelemetryDeliveryStatus.CLEAR,
    **overrides: object,
) -> TelemetryDeliveryObservation:
    values: dict[str, object] = {
        "component": "hitl-release-worker",
        "signal": "traces",
        "provider": "aws.xray",
        "source_ref": "logs.hitl-release-worker",
        "window_started_at": START,
        "window_ended_at": END,
        "status": status,
    }
    if status is not TelemetryDeliveryStatus.CLEAR:
        values["reason_code"] = status.value
        values["affected_items"] = 1
    values.update(overrides)
    return TelemetryDeliveryObservation(**values)


def _profile(**overrides: object) -> TelemetryDeliveryProfile:
    values: dict[str, object] = {
        "window_started_at": START,
        "window_ended_at": END,
        "requirements": (REQUIREMENT,),
    }
    values.update(overrides)
    return TelemetryDeliveryProfile(**values)


def test_clear_bounded_window_is_complete_without_claiming_item_delivery() -> None:
    evaluation = evaluate_telemetry_delivery((_observation(),), _profile())

    assert evaluation.complete is True
    assert evaluation.clear_route_count == 1
    assert evaluation.gaps == ()


def test_terminal_rejection_and_unavailable_source_fail_closed() -> None:
    rejected = evaluate_telemetry_delivery(
        (_observation(TelemetryDeliveryStatus.REJECTED),),
        _profile(),
    )
    unavailable = evaluate_telemetry_delivery(
        (_observation(TelemetryDeliveryStatus.UNAVAILABLE),),
        _profile(),
    )

    assert rejected.gaps == (
        "delivery_rejected:hitl-release-worker:traces:aws.xray",
    )
    assert unavailable.gaps == (
        "delivery_unavailable:hitl-release-worker:traces:aws.xray",
    )


def test_delivery_window_must_cover_the_certification_profile() -> None:
    evaluation = evaluate_telemetry_delivery(
        (_observation(window_started_at=START + timedelta(seconds=1)),),
        _profile(),
    )

    assert evaluation.gaps == (
        "delivery_window_incomplete:hitl-release-worker:traces:aws.xray",
    )


def test_retrying_is_configurable_but_never_hidden() -> None:
    observation = _observation(TelemetryDeliveryStatus.RETRYING)

    assert evaluate_telemetry_delivery((observation,), _profile()).complete is True
    strict = evaluate_telemetry_delivery(
        (observation,),
        _profile(reject_retrying=True),
    )
    assert strict.gaps == (
        "delivery_retrying:hitl-release-worker:traces:aws.xray",
    )


def test_delivery_contract_rejects_ambiguous_or_invalid_windows() -> None:
    with pytest.raises(ValidationError, match="cannot report affected"):
        _observation(affected_items=1)
    with pytest.raises(ValidationError, match="timezone-aware"):
        _observation(window_started_at=datetime(2026, 10, 7, 1, 0))
    with pytest.raises(ValidationError, match="must be unique"):
        _profile(requirements=(REQUIREMENT, REQUIREMENT))
