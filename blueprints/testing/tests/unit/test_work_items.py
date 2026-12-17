"""Tests for deterministic machine-readable work preparation."""

from __future__ import annotations

import json
from pathlib import Path

import pytest
from pydantic import ValidationError

from agentic_harness_testing.contracts import (
    CertificationPlan,
    CleanupRequirement,
    PlanRequest,
    ProbeBudget,
    ProbeDefinition,
    ResourceScope,
    RunnerKind,
    SideEffectClass,
)
from agentic_harness_testing.work_items import (
    WorkItem,
    WorkItemStatus,
    WorkPlan,
    build_work_plan,
    prepare_work_plan,
    render_work_plan_json,
    write_work_plan,
    write_work_plan_json,
)


def _probe(
    probe_id: str,
    *,
    dependencies: tuple[str, ...] = (),
    side_effect: SideEffectClass = SideEffectClass.NONE,
    concurrency_key: str | None = None,
) -> ProbeDefinition:
    return ProbeDefinition(
        probe_id=probe_id,
        title=probe_id,
        owner="agentic-testing",
        phase="local",
        dependencies=dependencies,
        runner_kind=RunnerKind.ADAPTER,
        runner_ref=f"agentic_harness_testing.certification:{probe_id}",
        side_effect=side_effect,
        resource_scope=(
            ResourceScope.EXTERNAL
            if side_effect is SideEffectClass.AWS_MUTATION
            else ResourceScope.NONE
        ),
        cleanup=(
            CleanupRequirement.OPTIONAL
            if side_effect is SideEffectClass.AWS_MUTATION
            else CleanupRequirement.NONE
        ),
        concurrency_key=concurrency_key,
        budget=ProbeBudget(
            wall_clock_seconds=60,
            aws_mutation_calls=(1 if side_effect is SideEffectClass.AWS_MUTATION else 0),
        ),
    )


def _certification_plan() -> CertificationPlan:
    return CertificationPlan(
        plan_id="certify-local",
        request=PlanRequest(request_id="request-local", profile="local"),
        probes=(
            _probe("doctor"),
            _probe(
                "deploy",
                dependencies=("doctor",),
                side_effect=SideEffectClass.AWS_MUTATION,
                concurrency_key="aws:deployment:test",
            ),
        ),
        source_fingerprint="source-a",
    )


def _work_item(
    work_item_id: str,
    *,
    dependency_ids: tuple[str, ...] = (),
    side_effect: SideEffectClass = SideEffectClass.NONE,
    concurrency_key: str | None = None,
) -> WorkItem:
    return WorkItem(
        work_item_id=work_item_id,
        dependency_ids=dependency_ids,
        owner="agentic-testing",
        phase="local",
        runner_ref=f"runner:{work_item_id}",
        public_contract_ref=f"contract:{work_item_id}",
        acceptance_ref=f"acceptance:{work_item_id}",
        expected_evidence_refs=(f"evidence:{work_item_id}",),
        side_effect=side_effect,
        concurrency_key=concurrency_key,
    )


def test_prepare_work_plan_projects_complete_immutable_work_items() -> None:
    source = _certification_plan()

    prepared = build_work_plan(
        source,
        allowed_write_paths=("blueprints/testing/**",),
        public_contract_version="2",
    )

    assert prepared.work_plan_id == source.plan_id
    assert prepared.source_plan_digest == source.digest
    assert len(prepared.digest) == 64
    assert prepared.digest == prepared.digest
    assert prepared.allowed_write_paths == ("blueprints/testing/**",)
    assert prepared.public_contract_version == "2"
    assert tuple(item.work_item_id for item in prepared.work_items) == (
        "doctor",
        "deploy",
    )
    deploy = prepared.work_items[1]
    assert deploy.dependency_ids == ("doctor",)
    assert deploy.owner == "agentic-testing"
    assert deploy.phase == "local"
    assert deploy.runner_ref == "agentic_harness_testing.certification:deploy"
    assert deploy.public_contract_ref == ("certification-plan:v2:certify-local#/probes/deploy")
    assert deploy.acceptance_ref == "probe-result:deploy#/terminal_status"
    assert deploy.allowed_write_paths == ("blueprints/testing/**",)
    assert deploy.budget == source.probes[1].budget
    assert deploy.expected_evidence_refs == ("probe-result:deploy",)
    assert deploy.side_effect is SideEffectClass.AWS_MUTATION
    assert deploy.resource_scope is ResourceScope.EXTERNAL
    assert deploy.cleanup is CleanupRequirement.OPTIONAL
    assert deploy.concurrency_key == "aws:deployment:test"
    assert deploy.terminal_status is WorkItemStatus.PENDING

    with pytest.raises(ValidationError):
        deploy.owner = "changed"  # type: ignore[misc]


def test_work_plan_rejects_duplicate_missing_and_out_of_order_dependencies() -> None:
    first = _work_item("first")
    second = _work_item("second", dependency_ids=("first",))
    common = {
        "work_plan_id": "work",
        "source_plan_id": "source",
        "source_plan_digest": "a" * 64,
        "source_fingerprint": "source-a",
    }

    with pytest.raises(ValidationError, match="item ids must be unique"):
        WorkPlan(work_items=(first, first), **common)
    with pytest.raises(ValidationError, match="missing dependencies"):
        WorkPlan(
            work_items=(_work_item("second", dependency_ids=("missing",)),),
            **common,
        )
    with pytest.raises(ValidationError, match="precedes dependencies"):
        WorkPlan(work_items=(second, first), **common)


def test_aws_mutating_work_item_requires_concurrency_key() -> None:
    with pytest.raises(ValidationError, match="require a concurrency key"):
        _work_item("deploy", side_effect=SideEffectClass.AWS_MUTATION)


def test_json_rendering_and_writer_are_deterministic(tmp_path: Path) -> None:
    prepared = prepare_work_plan(_certification_plan())

    first = render_work_plan_json(prepared)
    second = render_work_plan_json(prepared)
    destination = tmp_path / "nested" / "work-items.json"

    assert first == second
    assert first.endswith("\n")
    assert json.loads(first)["work_items"][1]["work_item_id"] == "deploy"
    assert write_work_plan_json(prepared, destination) == destination
    assert destination.read_text(encoding="utf-8") == first
    assert write_work_plan(prepared, destination) == destination


def test_work_plan_rejects_duplicate_write_paths() -> None:
    with pytest.raises(ValidationError, match="allowed write paths must be unique"):
        build_work_plan(
            _certification_plan(),
            allowed_write_paths=("blueprints/testing/**", "blueprints/testing/**"),
        )
