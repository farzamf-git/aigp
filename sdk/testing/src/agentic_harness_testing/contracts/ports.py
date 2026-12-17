"""Public dependency-injection ports for the certification engine."""

from __future__ import annotations

from collections.abc import Sequence
from pathlib import Path
from typing import Protocol

from agentic_harness_delivery.deployment import DeploymentPlan, PlanResult, TeardownPlan
from agentic_harness_testing.contracts.models import (
    AdoptionPlanFragment,
    AttemptDecision,
    BudgetReservation,
    CapabilityCatalog,
    CertificationPlan,
    EvidenceReference,
    ExecutionContext,
    Lease,
    LeaseRequest,
    OperationAttempt,
    PlanRequest,
    ProbeDefinition,
    ProbeResult,
    ProbeUsage,
    ResourceManifest,
)


class CapabilityManifestLoader(Protocol):
    def load(self, paths: Sequence[Path]) -> CapabilityCatalog: ...


class EvidenceReader(Protocol):
    def read(self, probe_id: str) -> ProbeResult | None: ...


class CertificationPlanner(Protocol):
    def plan(
        self,
        request: PlanRequest,
        *,
        capabilities: tuple[str, ...],
        evidence: EvidenceReader,
    ) -> CertificationPlan: ...


class ProbeExecutor(Protocol):
    def execute(
        self,
        probe: ProbeDefinition,
        context: ExecutionContext,
    ) -> ProbeResult: ...


class EvidenceStore(EvidenceReader, Protocol):
    def write(self, result: ProbeResult) -> EvidenceReference: ...


class BudgetLedger(Protocol):
    def reserve(self, probe: ProbeDefinition) -> BudgetReservation: ...

    def consume(self, usage: ProbeUsage) -> None: ...


class AttemptLedger(Protocol):
    def authorize(self, operation: OperationAttempt) -> AttemptDecision: ...


class LeasePort(Protocol):
    def acquire(self, request: LeaseRequest) -> Lease: ...

    def heartbeat(self, lease: Lease) -> Lease: ...

    def release(self, lease: Lease) -> None: ...


class DeploymentPort(Protocol):
    def apply(self, plan: DeploymentPlan) -> PlanResult: ...

    def teardown(self, plan: TeardownPlan) -> PlanResult: ...

    def verify(self, manifest: ResourceManifest) -> tuple[str, ...]: ...


class AdoptionContributor(Protocol):
    def contribute(self, request: PlanRequest) -> AdoptionPlanFragment: ...
