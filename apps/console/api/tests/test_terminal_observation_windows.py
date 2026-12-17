"""Terminal observations share the ordinary window without asserting success."""

from datetime import UTC, datetime, timedelta

import pytest
from pydantic import ValidationError

from aigp_console_api.onboarding.workflow_windows import ORDINARY_WORKFLOW_WINDOW_SECONDS
from aigp_console_api.onboarding_contracts import (
    TerminalFailureObservation,
    TerminalNonAcceptanceObservation,
)


def values(model, seconds):
    observed = datetime(2020, 1, 1, tzinfo=UTC)
    value = dict(
        scope_ref="scope:controlled",
        operation_ref="operation:controlled",
        effect_ref="effect:controlled",
        plan_ref="plan:controlled",
        plan_digest="sha256:" + "a" * 64,
        command_digest="sha256:" + "b" * 64,
        target_binding_ref="binding:controlled",
        target_epoch=1,
        desired_postcondition_digest="sha256:" + "c" * 64,
        owner="finops",
        adapter_ref="adapter:controlled",
        adapter_version="2",
        native_operation_ref="provider-request:controlled",
        reason_code="ordinary_provider_terminal_failure",
        source="controlled-original-readback",
        observed_at=observed,
        expires_at=observed + timedelta(seconds=seconds),
        accounting_obligations_resolved=True,
    )
    if model is TerminalFailureObservation:
        value.update(
            schema_version="aigp.provider-terminal-failure.v1",
            owner_obligations_resolved=True,
        )
    else:
        value.update(
            schema_version="aigp.acceptance-terminal-nonacceptance.v1",
            disposition="acceptance_not_established",
            native_outcome="succeeded",
            accounting_status="settled",
            snapshot_ref="snapshot:controlled",
            snapshot_digest="sha256:" + "d" * 64,
            source_subject_ref="source:controlled",
            source_revision="original-reviewed-revision",
            sdk_release_ref="sdk:controlled",
            snapshot_configuration_digest="sha256:" + "e" * 64,
            recovery_reader_digest="sha256:" + "f" * 64,
            recovery_configuration_digest="sha256:" + "a" * 64,
            captured_response_digest="sha256:" + "b" * 64,
            reason_code="acceptance_delivery_unverifiable",
            dispatch_quiescent=True,
            pending_delivery_obligations_preserved=True,
        )
    return value


@pytest.mark.parametrize("model", [TerminalFailureObservation, TerminalNonAcceptanceObservation])
@pytest.mark.parametrize("seconds", [120, 300, 301, 1199, ORDINARY_WORKFLOW_WINDOW_SECONDS])
def test_terminal_observation_accepts_shared_window_and_historical_parse(model, seconds):
    observation = model.model_validate(values(model, seconds))
    assert (observation.expires_at - observation.observed_at).total_seconds() == seconds
    assert observation.model_dump(mode="json")["schema_version"] == values(model, seconds)["schema_version"]


@pytest.mark.parametrize("model", [TerminalFailureObservation, TerminalNonAcceptanceObservation])
@pytest.mark.parametrize("seconds", [-1, 0, ORDINARY_WORKFLOW_WINDOW_SECONDS + 1, 86400])
def test_terminal_observation_rejects_nonpositive_or_overlong_window(model, seconds):
    with pytest.raises(ValidationError):
        model.model_validate(values(model, seconds))


@pytest.mark.parametrize("model", [TerminalFailureObservation, TerminalNonAcceptanceObservation])
def test_terminal_observation_preserves_closed_fields_and_strict_accounting_boolean(model):
    with pytest.raises(ValidationError):
        model.model_validate({**values(model, 1200), "caller_success": True})
    with pytest.raises(ValidationError):
        model.model_validate({**values(model, 1200), "accounting_obligations_resolved": 1})
