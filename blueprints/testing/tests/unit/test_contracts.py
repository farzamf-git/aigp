"""Unit tests for immutable certification contracts."""

from datetime import UTC, datetime, timedelta

import pytest
from pydantic import ValidationError

from agentic_harness_delivery.deployment import DeploymentPlan, PlanResult, TeardownPlan
from agentic_harness_testing import (
    ApplicabilityDecision,
    CertificationPlan,
    FailureClass,
    FailureClassification,
    PlanRequest,
    ProbeBudget,
    ProbeDefinition,
    ProbeResult,
    ProbeStatus,
    RunnerKind,
    SideEffectClass,
)
from agentic_harness_testing.contracts.ports import DeploymentPort, EvidenceStore


def _probe(probe_id: str, *, dependencies: tuple[str, ...] = ()) -> ProbeDefinition:
    return ProbeDefinition(
        probe_id=probe_id,
        title=probe_id,
        owner="agentic-testing",
        phase="local",
        dependencies=dependencies,
        runner_kind=RunnerKind.ADAPTER,
        runner_ref=f"test:{probe_id}",
    )


def test_plan_is_immutable_digest_bound_and_dependency_ordered() -> None:
    plan = CertificationPlan(
        plan_id="plan-1",
        request=PlanRequest(request_id="request-1", profile="local"),
        probes=(_probe("first"), _probe("second", dependencies=("first",))),
        source_fingerprint="source-a",
    )

    assert len(plan.digest) == 64
    assert plan.digest == plan.digest
    with pytest.raises(ValidationError):
        plan.probes = ()  # type: ignore[misc]


def test_plan_rejects_missing_or_out_of_order_dependencies() -> None:
    request = PlanRequest(request_id="request-1", profile="local")
    with pytest.raises(ValidationError, match="precedes dependencies"):
        CertificationPlan(
            plan_id="plan-1",
            request=request,
            probes=(_probe("second", dependencies=("first",)), _probe("first")),
            source_fingerprint="source-a",
        )
    with pytest.raises(ValidationError, match="missing dependencies"):
        CertificationPlan(
            plan_id="plan-1",
            request=request,
            probes=(_probe("second", dependencies=("missing",)),),
            source_fingerprint="source-a",
        )


def test_inapplicable_probe_requires_a_reason() -> None:
    with pytest.raises(ValidationError, match="require a reason"):
        ApplicabilityDecision(applicable=False)


def test_model_probe_requires_a_model_call_budget() -> None:
    with pytest.raises(ValidationError, match="model-call budget"):
        ProbeDefinition(
            probe_id="model",
            title="model",
            owner="inference",
            phase="live",
            runner_kind=RunnerKind.PYTHON,
            runner_ref="agentic_harness.execution.inference.certification:probe",
            side_effect=SideEffectClass.MODEL,
            budget=ProbeBudget(model_calls=0),
        )


def test_non_retryable_failure_classes_fail_closed() -> None:
    with pytest.raises(ValidationError, match="cannot be retryable"):
        FailureClassification(
            failure_class=FailureClass.AUTHORIZATION,
            retryable=True,
            owner="identity",
            fingerprint="a" * 64,
            summary="denied",
        )


def test_failed_result_requires_failure_classification() -> None:
    now = datetime.now(UTC)
    with pytest.raises(ValidationError, match="require a failure classification"):
        ProbeResult(
            probe_id="probe",
            status=ProbeStatus.FAIL,
            summary="failed",
            started_at=now,
            ended_at=now + timedelta(seconds=1),
            source_fingerprint="source-a",
        )


def test_integration_ports_use_typed_public_contracts() -> None:
    evidence_annotation = EvidenceStore.write.__annotations__["return"]
    assert evidence_annotation == "EvidenceReference"

    assert DeploymentPort.apply.__annotations__ == {
        "plan": "DeploymentPlan",
        "return": "PlanResult",
    }
    assert DeploymentPort.teardown.__annotations__ == {
        "plan": "TeardownPlan",
        "return": "PlanResult",
    }
    assert DeploymentPlan is not None
    assert TeardownPlan is not None
    assert PlanResult is not None
