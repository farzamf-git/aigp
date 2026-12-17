"""Immutable machine-readable work preparation contracts."""

from __future__ import annotations

import hashlib
import json
from enum import StrEnum

from pydantic import Field, model_validator

from agentic_harness.shared.contracts import ImmutableSchema
from agentic_harness_testing.contracts import (
    CleanupRequirement,
    ProbeBudget,
    ResourceScope,
    SideEffectClass,
)
from agentic_harness_testing.contracts.models import HEX_DIGEST_PATTERN, SAFE_ID_PATTERN


class WorkItemStatus(StrEnum):
    """Dispatch and terminal states for an implementation or certification item."""

    PENDING = "PENDING"
    PASS = "PASS"
    FAIL = "FAIL"
    BLOCKED = "BLOCKED"
    CANCELLED = "CANCELLED"


class WorkItem(ImmutableSchema):
    """One ordered, independently assignable certification work item."""

    schema_version: str = Field(default="1", pattern=r"^1$")
    work_item_id: str = Field(pattern=SAFE_ID_PATTERN)
    dependency_ids: tuple[str, ...] = ()
    owner: str = Field(min_length=1, max_length=256)
    phase: str = Field(min_length=1, max_length=128)
    runner_ref: str = Field(min_length=1, max_length=2048)
    public_contract_ref: str = Field(min_length=1, max_length=2048)
    acceptance_ref: str = Field(min_length=1, max_length=2048)
    allowed_write_paths: tuple[str, ...] = ()
    budget: ProbeBudget = Field(default_factory=ProbeBudget)
    expected_evidence_refs: tuple[str, ...]
    side_effect: SideEffectClass = SideEffectClass.NONE
    resource_scope: ResourceScope = ResourceScope.NONE
    cleanup: CleanupRequirement = CleanupRequirement.NONE
    concurrency_key: str | None = Field(default=None, min_length=1, max_length=512)
    terminal_status: WorkItemStatus = WorkItemStatus.PENDING

    @model_validator(mode="after")
    def _validate_dependencies_and_mutation_safety(self) -> WorkItem:
        if len(self.dependency_ids) != len(set(self.dependency_ids)):
            raise ValueError("work item dependency ids must be unique")
        if self.work_item_id in self.dependency_ids:
            raise ValueError("a work item cannot depend on itself")
        if len(self.expected_evidence_refs) != len(set(self.expected_evidence_refs)):
            raise ValueError("expected evidence refs must be unique")
        if len(self.allowed_write_paths) != len(set(self.allowed_write_paths)):
            raise ValueError("allowed write paths must be unique")
        if not self.expected_evidence_refs:
            raise ValueError("at least one expected evidence ref is required")
        if self.side_effect is SideEffectClass.AWS_MUTATION and self.concurrency_key is None:
            raise ValueError("AWS-mutating work items require a concurrency key")
        return self


class WorkPlan(ImmutableSchema):
    """Ordered work-item projection of one immutable certification plan."""

    schema_version: str = Field(default="1", pattern=r"^1$")
    work_plan_id: str = Field(pattern=SAFE_ID_PATTERN)
    source_plan_id: str = Field(pattern=SAFE_ID_PATTERN)
    source_plan_digest: str = Field(pattern=HEX_DIGEST_PATTERN)
    source_fingerprint: str = Field(min_length=1, max_length=256)
    public_contract_version: str = Field(
        default="1",
        min_length=1,
        max_length=64,
    )
    allowed_write_paths: tuple[str, ...] = ()
    work_items: tuple[WorkItem, ...]

    @model_validator(mode="after")
    def _validate_ordered_dependency_closure(self) -> WorkPlan:
        if len(self.allowed_write_paths) != len(set(self.allowed_write_paths)):
            raise ValueError("allowed write paths must be unique")
        if any(not path for path in self.allowed_write_paths):
            raise ValueError("allowed write paths cannot be empty")

        work_item_ids = tuple(item.work_item_id for item in self.work_items)
        if len(work_item_ids) != len(set(work_item_ids)):
            raise ValueError("work plan item ids must be unique")

        selected = set(work_item_ids)
        completed: set[str] = set()
        for item in self.work_items:
            missing = set(item.dependency_ids) - selected
            if missing:
                raise ValueError(
                    f"work item {item.work_item_id!r} has missing dependencies: {sorted(missing)}"
                )
            out_of_order = set(item.dependency_ids) - completed
            if out_of_order:
                raise ValueError(
                    f"work item {item.work_item_id!r} precedes dependencies: {sorted(out_of_order)}"
                )
            completed.add(item.work_item_id)
        return self

    @property
    def digest(self) -> str:
        """Return the canonical SHA-256 digest of this work plan."""

        payload = self.model_dump(mode="json")
        encoded = json.dumps(payload, sort_keys=True, separators=(",", ":")).encode()
        return hashlib.sha256(encoded).hexdigest()
