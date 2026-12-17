"""Versioned orchestration plans passed to execution adapters."""

from __future__ import annotations

import hashlib
import json
from dataclasses import dataclass, field, fields
from decimal import Decimal

from agentic_harness.execution.orchestration.definitions.graph import PhaseGraph
from agentic_harness.execution.orchestration.definitions.policy import (
    CoordinationPolicy,
    DurableCompatibilityPolicy,
    ExecutionLimits,
)
from agentic_harness.execution.orchestration.definitions.versioning import ExecutionBinding


@dataclass(frozen=True, slots=True)
class OrchestrationPlan:
    """A versioned graph plus portable governance and compatibility metadata."""

    name: str
    version: str
    graph: PhaseGraph
    allowed_targets: frozenset[str] = frozenset()
    schema_version: str = "2.0"
    execution_limits: ExecutionLimits = field(default_factory=ExecutionLimits)
    coordination: CoordinationPolicy = field(default_factory=CoordinationPolicy)
    durable_compatibility: DurableCompatibilityPolicy | None = None

    def __post_init__(self) -> None:
        if not self.name.strip():
            raise ValueError("OrchestrationPlan.name must be non-empty")
        if not self.version.strip():
            raise ValueError("OrchestrationPlan.version must be non-empty")
        if not self.schema_version.strip():
            raise ValueError("OrchestrationPlan.schema_version must be non-empty")

    def canonical_manifest(self) -> dict[str, object]:
        """Return the stable, callable-free graph contract used for review/replay."""

        limits = {
            item.name: _manifest_scalar(getattr(self.execution_limits, item.name))
            for item in fields(self.execution_limits)
        }
        coordination = {
            item.name: _manifest_scalar(getattr(self.coordination, item.name))
            for item in fields(self.coordination)
        }
        durable = (
            {
                item.name: _manifest_scalar(
                    getattr(self.durable_compatibility, item.name)
                )
                for item in fields(self.durable_compatibility)
            }
            if self.durable_compatibility is not None
            else None
        )
        steps: list[dict[str, object]] = []
        for step in self.graph.steps:
            steps.append(
                {
                    "id": step.id,
                    "description": step.description,
                    "terminal": step.terminal,
                    "depends_on": list(step.depends_on),
                    "join": {
                        "mode": step.join.mode.value,
                        "quorum": step.join.quorum,
                    },
                    "target_ref": step.target_ref,
                    "operation": step.operation,
                    "input_contract_ref": step.input_contract_ref,
                    "output_contract_ref": step.output_contract_ref,
                    "authorization_action": step.authorization_action,
                    "context_fields": list(step.context_fields),
                    "optional": step.optional,
                    "role_ref": step.role_ref,
                    "condition_ref": step.condition_ref,
                    "loop": (
                        {
                            "max_iterations": step.loop.max_iterations,
                            "termination_condition_ref": step.loop.termination_condition_ref,
                        }
                        if step.loop is not None
                        else None
                    ),
                    "acceptance": (
                        {
                            "contract_ref": step.acceptance.contract_ref,
                            "required_evidence_refs": list(
                                step.acceptance.required_evidence_refs
                            ),
                            "minimum_confidence": step.acceptance.minimum_confidence,
                        }
                        if step.acceptance is not None
                        else None
                    ),
                    "verification": (
                        {
                            "checker_role_ref": step.verification.checker_role_ref,
                            "maker_role_refs": list(step.verification.maker_role_refs),
                            "independence": [
                                item.value for item in step.verification.independence
                            ],
                            "rejection_reason": step.verification.rejection_reason.value,
                            "max_rechecks": step.verification.max_rechecks,
                        }
                        if step.verification is not None
                        else None
                    ),
                    "dynamic_expansion": (
                        {
                            "manifest_ref": step.dynamic_expansion.manifest_ref,
                            "max_nodes": step.dynamic_expansion.max_nodes,
                            "allowed_target_refs": sorted(
                                step.dynamic_expansion.allowed_target_refs
                            ),
                        }
                        if step.dynamic_expansion is not None
                        else None
                    ),
                }
            )
        return {
            "schema_version": self.schema_version,
            "name": self.name,
            "version": self.version,
            "allowed_targets": sorted(self.allowed_targets),
            "execution_limits": limits,
            "coordination": coordination,
            "durable_compatibility": durable,
            "steps": steps,
        }

    @property
    def digest(self) -> str:
        """Return the canonical graph-contract digest."""

        encoded = json.dumps(
            self.canonical_manifest(),
            sort_keys=True,
            separators=(",", ":"),
        ).encode()
        return f"sha256:{hashlib.sha256(encoded).hexdigest()}"

    def bind_execution(
        self,
        *,
        authority_version: int,
        policy_session_ref: str,
    ) -> ExecutionBinding:
        """Create the durable replay binding declared by this plan."""

        durable = self.durable_compatibility
        if durable is None:
            raise ValueError("plan does not declare durable compatibility metadata")
        return ExecutionBinding(
            graph_name=self.name,
            graph_version=self.version,
            graph_digest=self.digest,
            contract_bundle_ref=durable.contract_bundle_ref,
            authority_version=authority_version,
            adapter_version=durable.adapter_version,
            worker_build_id=durable.worker_build_id,
            policy_session_ref=policy_session_ref,
        )

    @classmethod
    def legacy(cls, graph: PhaseGraph) -> OrchestrationPlan:
        """Wrap the compatibility graph API without claiming production metadata."""

        return cls(name="legacy-phase-graph", version="legacy", graph=graph)


def coerce_plan(value: PhaseGraph | OrchestrationPlan) -> OrchestrationPlan:
    return value if isinstance(value, OrchestrationPlan) else OrchestrationPlan.legacy(value)


def _manifest_scalar(value: object) -> object:
    if isinstance(value, Decimal):
        return str(value)
    if hasattr(value, "value"):
        return getattr(value, "value")
    if isinstance(value, frozenset):
        return sorted(value)
    return value
