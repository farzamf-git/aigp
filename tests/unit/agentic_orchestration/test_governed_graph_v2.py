"""Governed graph v2 contracts, limits, taxonomy, and durable compatibility."""

from __future__ import annotations

from dataclasses import replace
from datetime import UTC, datetime, timedelta
from decimal import Decimal

import pytest

from agentic_harness.execution.orchestration import (
    AcceptanceCriteria,
    AgentCorePolicyDecision,
    AgentCoreTemporalPolicyControl,
    CompatibilityDecision,
    CoordinationEnvelope,
    DeliveryDisposition,
    DurableCompatibilityPolicy,
    DynamicExpansionPolicy,
    ExecutionBinding,
    ExecutionLimitExceeded,
    ExecutionLimits,
    ExecutionUsage,
    GraphDiff,
    GraphValidationError,
    GraphValidator,
    JoinMode,
    JoinPolicy,
    MastCategory,
    MastFailureMode,
    OrchestrationPlan,
    PhaseGraph,
    PolicySessionScope,
    SequentialExecutor,
    Step,
    StepExecutionContext,
    TerminalReason,
    VerificationIndependence,
    VerificationPolicy,
    assess_execution_compatibility,
    diff_plans,
    mast_modes_by_category,
    render_mermaid,
)
from agentic_harness.execution.runtime.agentcore.orchestration import (
    ExecuteOrchestrationStepCommand,
)
from agentic_harness_testing.orchestration import (
    certify_orchestration_evidence,
    mast_fault_catalog,
    require_complete_mast_coverage,
)


def _step(
    step_id: str,
    *,
    depends_on: tuple[str, ...] = (),
    terminal: bool = False,
    join: JoinPolicy = JoinPolicy(),
) -> Step:
    role = "checker" if terminal else f"maker:{step_id}"
    return Step(
        step_id,
        step_id,
        lambda _record: True,
        terminal=terminal,
        depends_on=depends_on,
        target_ref=None if terminal else f"target:{step_id}",
        operation=f"test.{step_id}",
        input_contract_ref=f"test/{step_id}-input@v1",
        output_contract_ref=f"test/{step_id}-output@v1",
        authorization_action=f"step:{step_id}",
        context_fields=("journey_id", "authority_ref"),
        verification_required=terminal,
        role_ref=role,
        condition_ref=f"condition:{step_id}@v1",
        join=join,
        acceptance=AcceptanceCriteria("test/acceptance@v1") if terminal else None,
        verification=VerificationPolicy(
            checker_role_ref="checker",
            maker_role_refs=("maker:work",),
            independence=(
                VerificationIndependence.IDENTITY,
                VerificationIndependence.AUTHORITY,
            ),
        )
        if terminal
        else None,
    )


def _plan(*, limits: ExecutionLimits | None = None) -> OrchestrationPlan:
    return OrchestrationPlan(
        name="governed-test",
        version="2.0.0",
        graph=PhaseGraph(
            (
                _step("work"),
                _step("verify", depends_on=("work",), terminal=True),
            )
        ),
        allowed_targets=frozenset({"target:work"}),
        execution_limits=limits or ExecutionLimits(),
        durable_compatibility=DurableCompatibilityPolicy(
            contract_bundle_ref="contracts:test@v1",
            adapter_version="strands-adapter@v1",
            worker_build_id="worker:test-1",
            policy_session_scope=PolicySessionScope.TASK,
        ),
    )


def test_manifest_is_stable_callable_free_and_digest_bound() -> None:
    first = _plan()
    second = _plan()
    assert first.canonical_manifest() == second.canonical_manifest()
    assert first.digest == second.digest
    assert first.digest.startswith("sha256:")
    assert "precondition" not in str(first.canonical_manifest())
    assert first.bind_execution(
        authority_version=2,
        policy_session_ref="task:one",
    ).graph_digest == first.digest


def test_runtime_command_v2_requires_and_carries_the_execution_binding() -> None:
    plan = _plan()
    binding = plan.bind_execution(
        authority_version=2,
        policy_session_ref="task:one",
    )
    fields = {
        "schema_id": "agentic.runtime.orchestration-step.command@v2",
        "execution_ref": "execution:one",
        "application_ref": "application:one",
        "step_id": "work",
        "operation": "test.work",
        "input_ref": "input:one",
        "input_digest": "sha256:" + "a" * 64,
        "authority_ref": "authority:one",
        "authority_version": 2,
        "target_ref": "target:work",
        "plan_version": plan.version,
        "journey_ref": "journey:one",
        "attempt": 1,
    }
    with pytest.raises(ValueError, match="requires execution_binding"):
        ExecuteOrchestrationStepCommand(**fields)
    command = ExecuteOrchestrationStepCommand(
        **fields,
        execution_binding=binding,
    )
    assert command.execution_binding == binding


def test_graph_render_and_diff_are_deterministic() -> None:
    before = _plan()
    after = replace(before, version="2.1.0")
    rendered = render_mermaid(before)
    difference = diff_plans(before, after)
    assert rendered.startswith("flowchart TD")
    assert before.digest in rendered
    assert isinstance(difference, GraphDiff)
    assert difference.changed
    assert difference.plan_metadata_changed


def test_same_version_graph_drift_is_not_replay_compatible() -> None:
    recorded = _plan().bind_execution(
        authority_version=2,
        policy_session_ref="task:one",
    )
    candidate = recorded.model_copy(
        update={"graph_digest": "sha256:" + "f" * 64}
    )
    assert (
        assess_execution_compatibility(recorded, candidate)
        is CompatibilityDecision.INCOMPATIBLE
    )


def test_any_and_quorum_joins_are_deterministic() -> None:
    any_step = _step(
        "join-any",
        depends_on=("a", "b"),
        join=JoinPolicy(JoinMode.ANY),
    )
    quorum_step = _step(
        "join-quorum",
        depends_on=("a", "b", "c"),
        join=JoinPolicy(JoinMode.QUORUM, quorum=2),
    )
    assert any_step.dependencies_satisfied({"b"})
    assert not any_step.dependencies_satisfied(set())
    assert quorum_step.dependencies_satisfied({"a", "c"})
    assert not quorum_step.dependencies_satisfied({"a"})


def test_dynamic_expansion_cannot_escape_plan_target_allowlist() -> None:
    expansion = replace(
        _step("expand"),
        dynamic_expansion=DynamicExpansionPolicy(
            manifest_ref="manifest:approved@v1",
            max_nodes=3,
            allowed_target_refs=frozenset({"target:undeclared"}),
        ),
    )
    plan = OrchestrationPlan(
        name="bad-dynamic",
        version="2",
        graph=PhaseGraph((expansion, _step("verify", depends_on=("expand",), terminal=True))),
        allowed_targets=frozenset({"target:expand"}),
    )
    with pytest.raises(GraphValidationError, match="dynamic-target"):
        GraphValidator().validate(plan)


def test_production_requires_explicit_checker_contract() -> None:
    terminal = Step(
        "verify",
        "verify",
        lambda _record: True,
        terminal=True,
        operation="test.verify",
        input_contract_ref="test/input@v1",
        output_contract_ref="test/output@v1",
        authorization_action="step:verify",
        context_fields=("journey_id",),
        verification_required=True,
        role_ref="checker",
        condition_ref="condition:always@v1",
    )
    with pytest.raises(GraphValidationError, match="acceptance-contract"):
        GraphValidator(production=True).validate(
            OrchestrationPlan(name="invalid", version="2", graph=PhaseGraph((terminal,)))
        )


async def test_structural_and_external_limits_fail_before_dispatch() -> None:
    calls: list[str] = []
    usage = ExecutionUsage(cost_usd=Decimal("2"))

    class _Runner:
        async def run_step(self, step_id: str) -> None:
            calls.append(step_id)

    with pytest.raises(ExecutionLimitExceeded) as failure:
        await SequentialExecutor(
            _plan(
                limits=ExecutionLimits(
                    max_node_invocations=5,
                    max_handoffs=5,
                    max_cost_usd=Decimal("1"),
                )
            ),
            _Runner(),
            usage_provider=lambda: usage,
        ).run()
    assert failure.value.dimension == "cost_usd"
    assert calls == []


async def test_conformance_report_binds_outcome_to_plan_and_limit_evidence() -> None:
    events: list[tuple[str, dict[str, object]]] = []

    class _Runner:
        async def run_step(self, _step_id: str) -> None:
            return None

    plan = _plan()
    outcome = await SequentialExecutor(
        plan,
        _Runner(),
        on_event=lambda event, **fields: events.append((event, fields)),
    ).run()
    report = certify_orchestration_evidence(
        plan=plan,
        outcome=outcome,
        events=events,
        covered_mast_modes=MastFailureMode,
    )
    assert report.plan_digest == plan.digest
    assert report.terminal_code == TerminalReason.VERIFIED
    assert report.mast_mode_count == 14


def test_coordination_envelope_is_typed_expiring_and_payload_free() -> None:
    envelope = CoordinationEnvelope(
        message_id="msg-1",
        delivery_id="delivery-1",
        correlation_id="journey-1",
        sender_ref="agent:a",
        recipient_ref="agent:b",
        task_ref="task:1",
        step_ref="work",
        input_contract_ref="test/work-input@v1",
        authority_ref="authority:1",
        authority_version=2,
        idempotency_key="task:1:work:1",
        expires_at=datetime.now(UTC) + timedelta(minutes=1),
        disposition=DeliveryDisposition.ACKNOWLEDGED,
    )
    assert not envelope.is_expired()
    assert "input_contract_ref" not in envelope.evidence_projection()
    assert "payload" not in CoordinationEnvelope.model_fields


def test_mast_taxonomy_is_complete_and_grouped_5_6_3() -> None:
    require_complete_mast_coverage(MastFailureMode)
    fixtures = mast_fault_catalog()
    require_complete_mast_coverage(fixture.mode for fixture in fixtures)
    assert len(fixtures) == 14
    grouped = mast_modes_by_category()
    assert len(MastFailureMode) == 14
    assert len(grouped[MastCategory.SYSTEM_DESIGN]) == 5
    assert len(grouped[MastCategory.INTER_AGENT_MISALIGNMENT]) == 6
    assert len(grouped[MastCategory.TASK_VERIFICATION]) == 3


def test_durable_binding_requires_continue_as_new_for_graph_or_worker_change() -> None:
    recorded = ExecutionBinding(
        graph_name="governed-test",
        graph_version="2.0.0",
        graph_digest="sha256:" + "a" * 64,
        contract_bundle_ref="contracts:test@v1",
        authority_version=3,
        adapter_version="strands@v1",
        worker_build_id="worker-1",
        policy_session_ref="task:1",
    )
    candidate = recorded.model_copy(
        update={
            "graph_version": "2.1.0",
            "graph_digest": "sha256:" + "b" * 64,
            "worker_build_id": "worker-2",
        }
    )
    assert (
        assess_execution_compatibility(recorded, candidate)
        is CompatibilityDecision.CONTINUE_AS_NEW
    )
    assert (
        assess_execution_compatibility(
            recorded,
            candidate.model_copy(update={"authority_version": 4}),
        )
        is CompatibilityDecision.INCOMPATIBLE
    )


def test_agentcore_policy_control_binds_action_to_logical_policy_session() -> None:
    plan = _plan()
    requests = []
    control = AgentCoreTemporalPolicyControl(
        authorizer=lambda request: (
            requests.append(request)
            or AgentCorePolicyDecision(
                allowed=True,
                decision_ref="decision:1",
                reason_code="allow",
            )
        )
    )
    control.validate_plan(plan)
    control.before_step(
        plan.graph.get("work"),  # type: ignore[arg-type]
        StepExecutionContext(
            journey_id="journey:1",
            policy_session_ref="task:1",
            authority_ref="authority:1",
            authority_version=2,
            graph_digest=plan.digest,
        ),
    )
    assert requests[0].policy_session_ref == "task:1"
    assert requests[0].action == "step:work"
    assert requests[0].graph_digest == plan.digest
