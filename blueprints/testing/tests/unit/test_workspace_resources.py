"""Evidence-workspace and resource-ownership lifecycle tests."""

from datetime import UTC, datetime

import pytest

from agentic_harness_testing import (
    CertificationPlan,
    EvidenceWorkspace,
    ExecutionContext,
    PlanRequest,
    ProbeDefinition,
    ProbeResult,
    ProbeStatus,
    ResourceReference,
    ResourceScope,
    RunnerKind,
)
from agentic_harness_testing.contracts import ResourceManifest
from agentic_harness_testing.lifecycle import (
    InMemoryResumeStore,
    LifecycleOrchestrator,
    merge_resource_manifest,
)

NOW = datetime(2026, 9, 27, tzinfo=UTC)


def test_evidence_workspace_confines_atomic_writes(tmp_path) -> None:
    workspace = EvidenceWorkspace(tmp_path / "run")

    evidence = workspace.write_json("probes/result.json", {"status": "PASS"})

    assert evidence.read_text(encoding="utf-8").endswith("\n")
    assert workspace.relative(evidence) == "probes/result.json"
    with pytest.raises(ValueError, match="escaped"):
        workspace.write_text("../outside.txt", "no")


def test_resource_manifest_rejects_conflicting_ownership() -> None:
    first = ResourceReference(
        resource_id="stack-1",
        resource_type="cloudformation-stack",
        reference="arn:stack:first",
        owner="deployment",
        scope=ResourceScope.DISPOSABLE,
    )
    manifest = merge_resource_manifest(
        ResourceManifest(run_id="run-1"),
        (first,),
    )

    with pytest.raises(ValueError, match="conflicting ownership"):
        merge_resource_manifest(
            manifest,
            (first.model_copy(update={"owner": "other"}),),
        )


def test_orchestrator_checkpoints_probe_resources() -> None:
    probe = ProbeDefinition(
        probe_id="deploy",
        title="deploy",
        owner="deployment",
        phase="live",
        runner_kind=RunnerKind.ADAPTER,
        runner_ref="deploy",
    )
    plan = CertificationPlan(
        plan_id="plan-1",
        request=PlanRequest(request_id="request-1", profile="live"),
        probes=(probe,),
        source_fingerprint="source",
    )
    resource = ResourceReference(
        resource_id="runtime-1",
        resource_type="agentcore-runtime",
        reference="arn:runtime:one",
        owner="deployment",
        scope=ResourceScope.EXTERNAL,
    )

    class Executor:
        def execute(self, definition, context):
            return ProbeResult(
                probe_id=definition.probe_id,
                status=ProbeStatus.PASS,
                summary="created",
                started_at=NOW,
                ended_at=NOW,
                source_fingerprint=context.plan_digest,
                resources=(resource,),
            )

    store = InMemoryResumeStore()
    LifecycleOrchestrator(
        executor=Executor(),
        resume_store=store,
        clock=lambda: NOW,
    ).run(
        plan,
        ExecutionContext(
            run_id="run-1",
            plan_digest=plan.digest,
            artifact_root="build/test",
        ),
    )

    snapshot = store.load("run-1")
    assert snapshot is not None
    assert snapshot.resources is not None
    assert snapshot.resources.resources == (resource,)
