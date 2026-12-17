"""Immutable, provider-neutral contracts for AIGP certification."""

from __future__ import annotations

import hashlib
import json
from datetime import UTC, datetime

from pydantic import Field, model_validator

from agentic_harness.shared.contracts import ImmutableSchema
from agentic_harness_testing.contracts.enums import (
    AttemptDecisionKind,
    CleanupRequirement,
    FailureClass,
    ProbeRequirement,
    ProbeStatus,
    ResourceScope,
    RunnerKind,
    SideEffectClass,
)

SAFE_ID_PATTERN = r"^[a-zA-Z0-9][a-zA-Z0-9_.:/@+-]{0,255}$"
HEX_DIGEST_PATTERN = r"^[0-9a-f]{64}$"


class ApplicabilityDecision(ImmutableSchema):
    """Environment-specific determination of whether a probe applies."""

    applicable: bool = True
    rule: str = Field(default="always", min_length=1, max_length=256)
    owner: str = Field(default="agentic-testing", min_length=1, max_length=256)
    reason: str | None = Field(default=None, min_length=1, max_length=2048)
    evidence_ref: str | None = Field(default=None, min_length=1, max_length=2048)

    @model_validator(mode="after")
    def _require_reason_when_inapplicable(self) -> ApplicabilityDecision:
        if not self.applicable and self.reason is None:
            raise ValueError("inapplicable probes require a reason")
        return self


class ProbeBudget(ImmutableSchema):
    """Hard upper bounds reserved before a probe starts."""

    wall_clock_seconds: int = Field(default=300, ge=1, le=86_400)
    provider_calls: int = Field(default=0, ge=0)
    aws_read_calls: int = Field(default=0, ge=0)
    aws_mutation_calls: int = Field(default=0, ge=0)
    model_calls: int = Field(default=0, ge=0)
    input_tokens: int = Field(default=0, ge=0)
    output_tokens: int = Field(default=0, ge=0)
    estimated_cost_usd: float = Field(default=0.0, ge=0.0)
    retry_events: int = Field(default=0, ge=0, le=4)
    diagnostic_reruns: int = Field(default=0, ge=0, le=1)
    waiter_polls: int = Field(default=0, ge=0)


class ProbeUsage(ImmutableSchema):
    """Actual bounded usage charged to a reservation."""

    provider_calls: int = Field(default=0, ge=0)
    aws_read_calls: int = Field(default=0, ge=0)
    aws_mutation_calls: int = Field(default=0, ge=0)
    model_calls: int = Field(default=0, ge=0)
    input_tokens: int = Field(default=0, ge=0)
    output_tokens: int = Field(default=0, ge=0)
    estimated_cost_usd: float = Field(default=0.0, ge=0.0)
    retry_events: int = Field(default=0, ge=0)
    waiter_polls: int = Field(default=0, ge=0)


class BudgetReservation(ImmutableSchema):
    """One immutable reservation issued before execution."""

    reservation_id: str = Field(pattern=SAFE_ID_PATTERN)
    probe_id: str = Field(pattern=SAFE_ID_PATTERN)
    budget: ProbeBudget


class ProbeDefinition(ImmutableSchema):
    """One independently diagnosable certification probe."""

    probe_id: str = Field(pattern=SAFE_ID_PATTERN)
    title: str = Field(min_length=1, max_length=512)
    owner: str = Field(min_length=1, max_length=256)
    phase: str = Field(min_length=1, max_length=128)
    dependencies: tuple[str, ...] = ()
    requirement: ProbeRequirement = ProbeRequirement.REQUIRED
    applicability: ApplicabilityDecision = Field(default_factory=ApplicabilityDecision)
    runner_kind: RunnerKind = RunnerKind.ADAPTER
    runner_ref: str = Field(min_length=1, max_length=2048)
    side_effect: SideEffectClass = SideEffectClass.NONE
    always_run: bool = False
    continue_on_degraded: bool = False
    cost_class: str = Field(default="none", min_length=1, max_length=64)
    resource_scope: ResourceScope = ResourceScope.NONE
    cleanup: CleanupRequirement = CleanupRequirement.NONE
    idempotency_key_ref: str | None = Field(default=None, min_length=1, max_length=512)
    concurrency_key: str | None = Field(default=None, min_length=1, max_length=512)
    budget: ProbeBudget = Field(default_factory=ProbeBudget)

    @model_validator(mode="after")
    def _validate_dependencies_and_lifecycle(self) -> ProbeDefinition:
        if len(self.dependencies) != len(set(self.dependencies)):
            raise ValueError("probe dependencies must be unique")
        if self.probe_id in self.dependencies:
            raise ValueError("a probe cannot depend on itself")
        if (
            self.side_effect is SideEffectClass.AWS_MUTATION
            and self.resource_scope is ResourceScope.DISPOSABLE
            and self.cleanup is not CleanupRequirement.REQUIRED
        ):
            raise ValueError("disposable AWS mutations require cleanup")
        if self.side_effect is SideEffectClass.MODEL and self.budget.model_calls < 1:
            raise ValueError("model probes require a positive model-call budget")
        return self

    @property
    def mutates_aws(self) -> bool:
        return self.side_effect is SideEffectClass.AWS_MUTATION


class IntegrationEdge(ImmutableSchema):
    """A consumer-owned cross-capability integration proof."""

    edge_id: str = Field(pattern=SAFE_ID_PATTERN)
    provider: str = Field(pattern=SAFE_ID_PATTERN)
    consumer: str = Field(pattern=SAFE_ID_PATTERN)
    contract: str = Field(min_length=1, max_length=256)
    probe_id: str = Field(pattern=SAFE_ID_PATTERN)
    required: bool = True


class ProviderLiveRequirement(ImmutableSchema):
    """Provider behavior a consumer must prove outside a reusable package."""

    requirement_id: str = Field(pattern=SAFE_ID_PATTERN)
    evidence_contract: str = Field(min_length=1, max_length=256)
    description: str = Field(min_length=1, max_length=1024)
    required: bool = True


class CapabilityManifest(ImmutableSchema):
    """Versioned certification registration for one AIGP capability."""

    schema_version: str = Field(default="1", pattern=r"^1$")
    capability: str = Field(pattern=SAFE_ID_PATTERN)
    owner: str = Field(min_length=1, max_length=256)
    catalog_ref: str = Field(pattern=SAFE_ID_PATTERN)
    fingerprint_paths: tuple[str, ...]
    probes: tuple[ProbeDefinition, ...]
    integration_edges: tuple[IntegrationEdge, ...] = ()
    provider_live_requirements: tuple[ProviderLiveRequirement, ...] = ()

    @model_validator(mode="after")
    def _validate_unique_registration(self) -> CapabilityManifest:
        probe_ids = tuple(probe.probe_id for probe in self.probes)
        if len(probe_ids) != len(set(probe_ids)):
            raise ValueError("capability probe ids must be unique")
        edge_ids = tuple(edge.edge_id for edge in self.integration_edges)
        if len(edge_ids) != len(set(edge_ids)):
            raise ValueError("integration edge ids must be unique")
        requirement_ids = tuple(
            requirement.requirement_id for requirement in self.provider_live_requirements
        )
        if len(requirement_ids) != len(set(requirement_ids)):
            raise ValueError("provider-live requirement ids must be unique")
        if not self.fingerprint_paths:
            raise ValueError("at least one fingerprint path is required")
        return self


class CapabilityCatalog(ImmutableSchema):
    """Complete loaded capability-manifest set."""

    manifests: tuple[CapabilityManifest, ...]

    @model_validator(mode="after")
    def _validate_unique_capabilities(self) -> CapabilityCatalog:
        names = tuple(manifest.capability for manifest in self.manifests)
        if len(names) != len(set(names)):
            raise ValueError("capability manifests must be unique")
        return self


class ApplicationAdapterBinding(ImmutableSchema):
    """One application-owned adapter for a selected AIGP capability."""

    capability: str = Field(pattern=SAFE_ID_PATTERN)
    module: str = Field(pattern=r"^[a-zA-Z_][a-zA-Z0-9_.]*$")
    role: str = Field(min_length=1, max_length=512)
    contract: str = Field(
        default="agentic.testing.adapter-binding@v1",
        pattern=SAFE_ID_PATTERN,
    )
    entrypoint: str = Field(pattern=r"^[a-zA-Z_][a-zA-Z0-9_]*$")
    conformance_probe_id: str = Field(pattern=SAFE_ID_PATTERN)


class ProviderLiveBinding(ImmutableSchema):
    """Application evidence probes satisfying one reusable live requirement."""

    requirement_id: str = Field(pattern=SAFE_ID_PATTERN)
    probe_ids: tuple[str, ...]

    @model_validator(mode="after")
    def _require_unique_probes(self) -> ProviderLiveBinding:
        if not self.probe_ids:
            raise ValueError("provider-live bindings require at least one probe")
        if len(self.probe_ids) != len(set(self.probe_ids)):
            raise ValueError("provider-live binding probe ids must be unique")
        return self


class ApplicationAssertion(ImmutableSchema):
    """One application-owned assertion referenced by a certification plan."""

    assertion_id: str = Field(pattern=SAFE_ID_PATTERN)
    kind: str = Field(pattern=SAFE_ID_PATTERN)
    input_ref: str = Field(min_length=1, max_length=2048)
    expected_outcome: str = Field(min_length=1, max_length=512)


class PlanRequest(ImmutableSchema):
    """Operator intent used to create a deterministic plan."""

    request_id: str = Field(pattern=SAFE_ID_PATTERN)
    profile: str = Field(min_length=1, max_length=128)
    selected_probe_ids: tuple[str, ...] = ()
    apply: bool = False
    strict: bool = False
    region: str | None = Field(default=None, min_length=1, max_length=64)


class CertificationPlan(ImmutableSchema):
    """Ordered, dependency-valid certification plan."""

    schema_version: str = Field(default="1", pattern=r"^1$")
    plan_id: str = Field(pattern=SAFE_ID_PATTERN)
    request: PlanRequest
    probes: tuple[ProbeDefinition, ...]
    source_fingerprint: str = Field(min_length=1, max_length=256)

    @model_validator(mode="after")
    def _validate_ordered_dependency_closure(self) -> CertificationPlan:
        probe_ids = tuple(probe.probe_id for probe in self.probes)
        if len(probe_ids) != len(set(probe_ids)):
            raise ValueError("plan probe ids must be unique")
        selected = set(probe_ids)
        completed: set[str] = set()
        for probe in self.probes:
            missing = set(probe.dependencies) - selected
            if missing:
                raise ValueError(
                    f"probe {probe.probe_id!r} has missing dependencies: {sorted(missing)}"
                )
            out_of_order = set(probe.dependencies) - completed
            if out_of_order:
                raise ValueError(
                    f"probe {probe.probe_id!r} precedes dependencies: {sorted(out_of_order)}"
                )
            completed.add(probe.probe_id)
        return self

    @property
    def digest(self) -> str:
        payload = self.model_dump(mode="json")
        encoded = json.dumps(payload, sort_keys=True, separators=(",", ":")).encode()
        return hashlib.sha256(encoded).hexdigest()


class ExecutionContext(ImmutableSchema):
    """Bounded context supplied to a probe executor."""

    run_id: str = Field(pattern=SAFE_ID_PATTERN)
    plan_digest: str = Field(pattern=HEX_DIGEST_PATTERN)
    apply: bool = False
    strict: bool = False
    artifact_root: str = Field(min_length=1, max_length=4096)
    attempt_id: str | None = Field(default=None, pattern=SAFE_ID_PATTERN)
    resource_namespace: str | None = Field(default=None, pattern=SAFE_ID_PATTERN)


class FailureClassification(ImmutableSchema):
    """Safe classification used for retry and owner routing."""

    failure_class: FailureClass
    retryable: bool = False
    owner: str = Field(min_length=1, max_length=256)
    fingerprint: str = Field(pattern=HEX_DIGEST_PATTERN)
    summary: str = Field(min_length=1, max_length=2048)

    @model_validator(mode="after")
    def _enforce_non_retryable_classes(self) -> FailureClassification:
        never_retry = {
            FailureClass.VALIDATION,
            FailureClass.AUTHENTICATION,
            FailureClass.AUTHORIZATION,
            FailureClass.CONFIGURATION,
            FailureClass.APPLICATION,
            FailureClass.UNSUPPORTED,
            FailureClass.QUOTA,
            FailureClass.BUDGET,
            FailureClass.BUSINESS_SIDE_EFFECT,
        }
        if self.retryable and self.failure_class in never_retry:
            raise ValueError(f"{self.failure_class.value} failures cannot be retryable")
        return self


class EvidenceReference(ImmutableSchema):
    """Content-addressed reference to sanitized evidence."""

    evidence_id: str = Field(pattern=SAFE_ID_PATTERN)
    kind: str = Field(pattern=SAFE_ID_PATTERN)
    digest: str = Field(pattern=HEX_DIGEST_PATTERN)
    location: str | None = Field(default=None, min_length=1, max_length=4096)


class ResourceReference(ImmutableSchema):
    """Exact owned or external resource reference."""

    resource_id: str = Field(pattern=SAFE_ID_PATTERN)
    resource_type: str = Field(pattern=SAFE_ID_PATTERN)
    reference: str = Field(min_length=1, max_length=2048)
    owner: str = Field(min_length=1, max_length=256)
    scope: ResourceScope
    cleanup_ref: str | None = Field(default=None, min_length=1, max_length=2048)


class ResourceManifest(ImmutableSchema):
    """Resources associated with one suite run."""

    schema_version: str = Field(default="1", pattern=r"^1$")
    run_id: str = Field(pattern=SAFE_ID_PATTERN)
    resources: tuple[ResourceReference, ...] = ()


class ProbeResult(ImmutableSchema):
    """One immutable probe outcome."""

    schema_version: str = Field(default="1", pattern=r"^1$")
    probe_id: str = Field(pattern=SAFE_ID_PATTERN)
    status: ProbeStatus
    summary: str = Field(min_length=1, max_length=2048)
    started_at: datetime
    ended_at: datetime
    source_fingerprint: str = Field(min_length=1, max_length=256)
    attempts: int = Field(default=1, ge=0)
    usage: ProbeUsage = Field(default_factory=ProbeUsage)
    evidence: tuple[EvidenceReference, ...] = ()
    resources: tuple[ResourceReference, ...] = ()
    failure: FailureClassification | None = None

    @model_validator(mode="after")
    def _validate_result(self) -> ProbeResult:
        if self.ended_at < self.started_at:
            raise ValueError("ended_at cannot precede started_at")
        if self.status is ProbeStatus.FAIL and self.failure is None:
            raise ValueError("failed probes require a failure classification")
        if self.status is not ProbeStatus.FAIL and self.failure is not None:
            raise ValueError("only failed probes may carry failure classification")
        return self


class OperationAttempt(ImmutableSchema):
    """One requested operation attempt charged to the shared ledger."""

    operation_id: str = Field(pattern=SAFE_ID_PATTERN)
    probe_id: str = Field(pattern=SAFE_ID_PATTERN)
    attempt_number: int = Field(ge=1)
    idempotent: bool = False
    side_effect: SideEffectClass = SideEffectClass.NONE


class AttemptDecision(ImmutableSchema):
    """Shared-ledger authorization for one operation attempt."""

    decision: AttemptDecisionKind
    reason: str = Field(min_length=1, max_length=1024)
    remaining_retry_events: int = Field(ge=0, le=4)


class LeaseRequest(ImmutableSchema):
    """Request for exclusive mutation ownership."""

    lease_id: str = Field(pattern=SAFE_ID_PATTERN)
    owner: str = Field(min_length=1, max_length=256)
    resource_key: str = Field(min_length=1, max_length=1024)
    ttl_seconds: int = Field(ge=30, le=3600)


class Lease(ImmutableSchema):
    """Fenced lease returned by a local or remote lease port."""

    lease_id: str = Field(pattern=SAFE_ID_PATTERN)
    owner: str = Field(min_length=1, max_length=256)
    resource_key: str = Field(min_length=1, max_length=1024)
    fencing_token: int = Field(ge=1)
    expires_at: datetime


class AdoptionPlanFragment(ImmutableSchema):
    """Application-owned contribution merged into a reusable plan."""

    application_id: str = Field(pattern=SAFE_ID_PATTERN)
    profile: str = Field(min_length=1, max_length=128)
    probes: tuple[ProbeDefinition, ...] = ()
    fingerprint_paths: tuple[str, ...] = ()


class ApplicationAdoptionManifest(ImmutableSchema):
    """Application-owned selection and proof obligations over AIGP."""

    schema_version: str = Field(default="1", pattern=r"^1$")
    contract: str = Field(
        default="agentic.testing.application-adoption@v1",
        pattern=r"^agentic\.testing\.application-adoption@v1$",
    )
    application_id: str = Field(pattern=SAFE_ID_PATTERN)
    profile: str = Field(min_length=1, max_length=128)
    capabilities: tuple[str, ...]
    capability_digest: str = Field(pattern=HEX_DIGEST_PATTERN)
    adapters: tuple[ApplicationAdapterBinding, ...]
    binding_digest: str = Field(pattern=HEX_DIGEST_PATTERN)
    provider_live_bindings: tuple[ProviderLiveBinding, ...]
    assertions: tuple[ApplicationAssertion, ...] = ()
    fragment: AdoptionPlanFragment
    source_fingerprint: str = Field(pattern=HEX_DIGEST_PATTERN)

    @model_validator(mode="after")
    def _validate_application_adoption(self) -> ApplicationAdoptionManifest:
        if not self.capabilities:
            raise ValueError("application adoption requires at least one capability")
        if len(self.capabilities) != len(set(self.capabilities)):
            raise ValueError("application capabilities must be unique")
        encoded_capabilities = json.dumps(
            self.capabilities,
            ensure_ascii=True,
            separators=(",", ":"),
        ).encode()
        expected_capability_digest = hashlib.sha256(encoded_capabilities).hexdigest()
        if self.capability_digest != expected_capability_digest:
            raise ValueError("application capability digest is invalid")
        adapter_capabilities = tuple(adapter.capability for adapter in self.adapters)
        if len(adapter_capabilities) != len(set(adapter_capabilities)):
            raise ValueError("application adapter capabilities must be unique")
        if adapter_capabilities != self.capabilities:
            raise ValueError("application adapters must exactly follow selected capability order")
        encoded_adapters = json.dumps(
            [adapter.model_dump(mode="json") for adapter in self.adapters],
            ensure_ascii=True,
            sort_keys=True,
            separators=(",", ":"),
        ).encode()
        expected_binding_digest = hashlib.sha256(encoded_adapters).hexdigest()
        if self.binding_digest != expected_binding_digest:
            raise ValueError("application adapter-binding digest is invalid")
        fragment_probe_ids = {probe.probe_id for probe in self.fragment.probes}
        missing_conformance = sorted(
            adapter.conformance_probe_id
            for adapter in self.adapters
            if adapter.conformance_probe_id not in fragment_probe_ids
        )
        if missing_conformance:
            raise ValueError(
                "application adapter conformance probes are not declared: "
                + ", ".join(missing_conformance)
            )
        requirement_ids = tuple(binding.requirement_id for binding in self.provider_live_bindings)
        if len(requirement_ids) != len(set(requirement_ids)):
            raise ValueError("provider-live requirement bindings must be unique")
        assertion_ids = tuple(assertion.assertion_id for assertion in self.assertions)
        if len(assertion_ids) != len(set(assertion_ids)):
            raise ValueError("application assertion ids must be unique")
        if self.fragment.application_id != self.application_id:
            raise ValueError("adoption fragment belongs to another application")
        if self.fragment.profile != self.profile:
            raise ValueError("adoption fragment profile differs from the manifest")
        return self

    @property
    def digest(self) -> str:
        """Return a stable content digest excluding no application-owned fields."""

        payload = self.model_dump(mode="json")
        encoded = json.dumps(
            payload,
            ensure_ascii=False,
            sort_keys=True,
            separators=(",", ":"),
        ).encode()
        return hashlib.sha256(encoded).hexdigest()


class RunSummary(ImmutableSchema):
    """Bounded aggregate outcome for one completed or interrupted run."""

    schema_version: str = Field(default="1", pattern=r"^1$")
    run_id: str = Field(pattern=SAFE_ID_PATTERN)
    plan_digest: str = Field(pattern=HEX_DIGEST_PATTERN)
    status: ProbeStatus
    passed: int = Field(ge=0)
    failed: int = Field(ge=0)
    skipped: int = Field(ge=0)
    started_at: datetime
    ended_at: datetime | None = None


def utc_now() -> datetime:
    """Return an aware UTC timestamp for adapters and deterministic injection."""

    return datetime.now(UTC)
