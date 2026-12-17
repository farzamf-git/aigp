"""Deterministic projection from certification plans to machine work plans."""

from __future__ import annotations

from agentic_harness_testing.contracts import CertificationPlan, ProbeDefinition
from agentic_harness_testing.work_items.models import WorkItem, WorkPlan


def _public_contract_ref(
    plan: CertificationPlan,
    probe: ProbeDefinition,
    *,
    version: str,
) -> str:
    return f"certification-plan:v{version}:{plan.plan_id}#/probes/{probe.probe_id}"


def _acceptance_ref(probe: ProbeDefinition) -> str:
    return f"probe-result:{probe.probe_id}#/terminal_status"


def _expected_evidence_refs(probe: ProbeDefinition) -> tuple[str, ...]:
    return (f"probe-result:{probe.probe_id}",)


def build_work_plan(
    plan: CertificationPlan,
    *,
    allowed_write_paths: tuple[str, ...] = (),
    public_contract_version: str = "1",
) -> WorkPlan:
    """Create a deterministic, execution-neutral work plan."""

    return WorkPlan(
        work_plan_id=plan.plan_id,
        source_plan_id=plan.plan_id,
        source_plan_digest=plan.digest,
        source_fingerprint=plan.source_fingerprint,
        public_contract_version=public_contract_version,
        allowed_write_paths=tuple(allowed_write_paths),
        work_items=tuple(
            WorkItem(
                work_item_id=probe.probe_id,
                dependency_ids=probe.dependencies,
                owner=probe.owner,
                phase=probe.phase,
                runner_ref=probe.runner_ref,
                public_contract_ref=_public_contract_ref(
                    plan,
                    probe,
                    version=public_contract_version,
                ),
                acceptance_ref=_acceptance_ref(probe),
                allowed_write_paths=tuple(allowed_write_paths),
                budget=probe.budget,
                expected_evidence_refs=_expected_evidence_refs(probe),
                side_effect=probe.side_effect,
                resource_scope=probe.resource_scope,
                cleanup=probe.cleanup,
                concurrency_key=probe.concurrency_key,
            )
            for probe in plan.probes
        ),
    )


prepare_work_plan = build_work_plan
work_plan_from_certification_plan = build_work_plan
