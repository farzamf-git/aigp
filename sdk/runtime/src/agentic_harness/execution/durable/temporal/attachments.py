"""Adopter-owned exact-run attachment contracts and safe native start.

This extension does not import application code, choose a workflow, allocate
infrastructure, or interpret business state. A host supplies its durable store,
current authorization, immutable snapshot verifier, and typed workflow input.
"""
from __future__ import annotations

import copy
import hashlib
from collections.abc import Awaitable, Callable
from datetime import UTC, datetime
from typing import Annotated, Any, Literal, Protocol

from pydantic import AwareDatetime, ConfigDict, Field, field_validator, model_validator

from agentic_harness.shared.config.canonical import content_digest
from agentic_harness.shared.contracts import ImmutableSchema

Reference = Annotated[str, Field(min_length=1, max_length=256, pattern=r"^[^\x00-\x1f\x7f]+$")]
Digest = Annotated[str, Field(pattern=r"^sha256:[0-9a-f]{64}$")]
Revision = Annotated[int, Field(strict=True, ge=1)]


class AttachmentModel(ImmutableSchema):
    model_config = ConfigDict(extra="forbid", frozen=True, validate_default=True)

    def detached(self):
        return type(self).model_validate_json(self.model_dump_json())

    @field_validator("*", mode="after")
    @classmethod
    def utc_dates(cls, value):
        return value.astimezone(UTC) if isinstance(value, datetime) else value


class ImmutableDownstreamBinding(AttachmentModel):
    target_ref: Reference
    immutable_version_ref: Reference
    configuration_digest: Digest
    verification_ref: Reference


class TemporalExecutionSnapshot(AttachmentModel):
    schema_id: Literal["aigp.temporal.execution-snapshot@v1"] = "aigp.temporal.execution-snapshot@v1"
    canonicalization_revision: Literal["aigp-json-v1"] = "aigp-json-v1"
    snapshot_ref: Reference
    platform_application_ref: Reference
    environment: Reference
    effective_control_digest: Digest
    configuration_digest: Digest
    contract_manifest_digest: Digest
    source_revision: Reference
    release_ref: Reference
    sdk_release_ref: Reference
    namespace_binding_ref: Reference
    namespace_name: Reference
    queue_binding_ref: Reference
    task_queue: Reference
    workflow_type: Reference
    worker_deployment_ref: Reference
    worker_deployment_name: Reference
    worker_build_id: Reference
    worker_image_digest: Digest
    worker_versioning_behavior: Literal["pinned", "auto_upgrade"]
    worker_verification_ref: Reference
    replay_verification_refs: tuple[Reference, ...] = Field(default=(), max_length=64)
    downstream_bindings: tuple[ImmutableDownstreamBinding, ...] = Field(default=(), max_length=128)
    codec_policy_ref: Reference
    codec_key_version_ref: Reference | None = None
    created_at: AwareDatetime

    @model_validator(mode="after")
    def complete(self):
        if len({item.target_ref for item in self.downstream_bindings}) != len(self.downstream_bindings):
            raise ValueError("downstream target bindings must be unique")
        if self.worker_versioning_behavior == "auto_upgrade" and not self.replay_verification_refs:
            raise ValueError("auto-upgrade requires replay verification")
        return self

    @property
    def digest(self):
        return payload_digest(self.model_dump(mode="json"))


class TemporalStartIntent(AttachmentModel):
    schema_id: Literal["aigp.temporal.start-intent@v1"] = "aigp.temporal.start-intent@v1"
    intent_ref: Reference
    platform_application_ref: Reference
    environment: Reference
    execution_ref: Reference
    workflow_id: Reference
    workflow_type: Reference
    namespace_name: Reference
    task_queue: Reference
    payload_digest: Digest
    snapshot_ref: Reference
    snapshot_digest: Digest
    authority_ref: Reference
    authority_revision: Revision
    operation_ref: Reference
    effect_ref: Reference
    execution_grant_ref: Reference
    revision: Revision = 1
    state: Literal["prepared", "dispatch_recorded", "uncertain", "run_registered", "blocked"] = "prepared"
    created_at: AwareDatetime


class TemporalExactRunBinding(AttachmentModel):
    schema_id: Literal["aigp.temporal.exact-run-binding@v1"] = "aigp.temporal.exact-run-binding@v1"
    execution_binding_ref: Reference
    intent_ref: Reference
    platform_application_ref: Reference
    environment: Reference
    execution_ref: Reference
    namespace_name: Reference
    workflow_id: Reference
    run_id: Reference
    workflow_type: Reference
    snapshot_ref: Reference
    snapshot_digest: Digest
    payload_digest: Digest
    start_effect_ref: Reference
    registration_verification_ref: Reference
    registered_at: AwareDatetime
    state: Literal["open", "closed", "blocked", "retention_expired"] = "open"


class TemporalStartStore(Protocol):
    """Production implementations must enforce a permanent scoped start fence.

    Reserve compares the complete immutable input on duplicate execution_ref.
    Register atomically stores the binding and advances the same intent's CAS
    revision. Starter and in-workflow registration of the same actual run may
    race; a different Run ID is always a conflict. Unknown dispatches never reset
    to prepared. Reads and returns are detached immutable values.
    """
    async def reserve(self, intent: TemporalStartIntent) -> TemporalStartIntent: ...
    async def binding(self, intent: TemporalStartIntent) -> TemporalExactRunBinding | None: ...
    async def transition(self, intent: TemporalStartIntent, state: str) -> TemporalStartIntent: ...
    async def register(self, intent: TemporalStartIntent, binding: TemporalExactRunBinding) -> TemporalExactRunBinding: ...


class TemporalAttachmentConflict(RuntimeError):
    pass


class TemporalStartUncertain(RuntimeError):
    """A possibly accepted start requires exact-run reconciliation, not replay."""


def payload_digest(payload: Any) -> str:
    return content_digest(payload)


def validate_exact_binding(intent, binding):
    fields = ("intent_ref", "platform_application_ref", "environment", "execution_ref",
              "namespace_name", "workflow_id", "workflow_type", "snapshot_ref",
              "snapshot_digest", "payload_digest")
    if any(getattr(intent, field) != getattr(binding, field) for field in fields):
        raise TemporalAttachmentConflict("EXACT_RUN_BINDING_MISMATCH")
    if binding.start_effect_ref != intent.effect_ref:
        raise TemporalAttachmentConflict("EXACT_RUN_EFFECT_MISMATCH")


def validate_start_identity(recorded, requested):
    fields = ("platform_application_ref", "environment", "execution_ref",
              "workflow_id", "workflow_type", "namespace_name", "task_queue",
              "payload_digest", "snapshot_ref", "snapshot_digest", "authority_ref",
              "authority_revision", "execution_grant_ref")
    if any(getattr(recorded, field) != getattr(requested, field) for field in fields):
        raise TemporalAttachmentConflict("EXECUTION_ALREADY_BOUND")


def exact_workflow_handle(client, binding: TemporalExactRunBinding):
    """There is deliberately no API that resolves the latest execution."""
    if client.namespace != binding.namespace_name or binding.state != "open":
        raise TemporalAttachmentConflict("EXACT_RUN_UNAVAILABLE")
    return client.get_workflow_handle(binding.workflow_id, run_id=binding.run_id)


class ExactTemporalStarter:
    def __init__(self, store: TemporalStartStore, *,
                 authorize: Callable[[TemporalStartIntent], Awaitable[None]],
                 verify_snapshot: Callable[[TemporalExecutionSnapshot], Awaitable[None]]):
        self.store = store
        self.authorize = authorize
        self.verify_snapshot = verify_snapshot

    async def start(self, client, intent: TemporalStartIntent, snapshot: TemporalExecutionSnapshot, payload: Any):
        from temporalio.common import (
            AutoUpgradeVersioningOverride,
            PinnedVersioningOverride,
            WorkerDeploymentVersion,
            WorkflowIDConflictPolicy,
            WorkflowIDReusePolicy,
        )
        # Authorizers, verifiers and stores may await external providers. Keep
        # the dispatched input detached from caller aliases across those waits.
        payload = copy.deepcopy(payload)
        intent, snapshot = intent.detached(), snapshot.detached()
        if (client.namespace, intent.namespace_name) != (snapshot.namespace_name, snapshot.namespace_name):
            raise TemporalAttachmentConflict("NAMESPACE_BINDING_MISMATCH")
        identity = (intent.platform_application_ref, intent.environment, intent.snapshot_ref, intent.snapshot_digest, intent.workflow_type, intent.task_queue)
        expected = (snapshot.platform_application_ref, snapshot.environment, snapshot.snapshot_ref, snapshot.digest, snapshot.workflow_type, snapshot.task_queue)
        if identity != expected or payload_digest(payload) != intent.payload_digest:
            raise TemporalAttachmentConflict("START_SNAPSHOT_MISMATCH")
        await self.authorize(intent)
        await self.verify_snapshot(snapshot)
        current = await self.store.reserve(intent)
        # A store may return the original operation for an idempotent retry;
        # content and scope still have to match before even reading a provider.
        validate_start_identity(current, intent)
        await self.authorize(current)
        existing = await self.store.binding(current)
        if existing is not None:
            validate_exact_binding(current, existing)
            description = await exact_workflow_handle(client, existing).describe()
            if (description.id, description.run_id, description.workflow_type) != (existing.workflow_id, existing.run_id, existing.workflow_type):
                raise TemporalAttachmentConflict("NATIVE_RUN_BINDING_MISMATCH")
            if description.status.name != "RUNNING":
                raise TemporalAttachmentConflict("EXACT_RUN_CLOSED")
            return existing
        if current.state != "prepared":
            raise TemporalStartUncertain("START_RECONCILIATION_REQUIRED")
        await self.authorize(current)
        dispatched = await self.store.transition(current, "dispatch_recorded")
        try:
            await self.authorize(dispatched)
            override = (PinnedVersioningOverride(WorkerDeploymentVersion(
                deployment_name=snapshot.worker_deployment_name,
                build_id=snapshot.worker_build_id))
                if snapshot.worker_versioning_behavior == "pinned"
                else AutoUpgradeVersioningOverride())
            handle = await client.start_workflow(current.workflow_type, payload,
                id=current.workflow_id, task_queue=current.task_queue,
                id_conflict_policy=WorkflowIDConflictPolicy.FAIL,
                id_reuse_policy=WorkflowIDReusePolicy.REJECT_DUPLICATE,
                versioning_override=override,
                request_eager_start=False)
            run_id = handle.run_id or handle.result_run_id
            if not run_id:
                raise TemporalAttachmentConflict("ACTUAL_RUN_ID_NOT_RETURNED")
            # Start receipts bind the returned native Run ID. Read-back verifies
            # its identity before registration; worker/compute attestation is a
            # separate requirement and never inferred from this success.
            description = await client.get_workflow_handle(current.workflow_id, run_id=run_id).describe()
            if (description.id, description.run_id, description.workflow_type) != (current.workflow_id, run_id, current.workflow_type):
                raise TemporalAttachmentConflict("NATIVE_RUN_BINDING_MISMATCH")
            ref = "temporal-execution:" + hashlib.sha256(f"{current.intent_ref}\0{run_id}".encode()).hexdigest()
            binding = TemporalExactRunBinding(execution_binding_ref=ref,
                **{field: getattr(current, field) for field in ("intent_ref", "platform_application_ref", "environment", "execution_ref", "namespace_name", "workflow_id", "workflow_type", "snapshot_ref", "snapshot_digest", "payload_digest")},
                run_id=run_id, start_effect_ref=current.effect_ref,
                registration_verification_ref="native-exact-run:" + ref,
                registered_at=datetime.now(UTC),
                state="open" if description.status.name == "RUNNING" else "closed")
            # Registration is a mutation too: revoked current authority leaves
            # the dispatch recoverable without falsely granting a new run.
            await self.authorize(dispatched)
            return await self.store.register(dispatched, binding)
        except Exception as error:
            try:
                await self.store.transition(dispatched, "uncertain")
            except Exception:
                # The durable dispatch record itself is already a replay fence.
                pass
            raise TemporalStartUncertain("START_RECONCILIATION_REQUIRED") from error


__all__ = ["ExactTemporalStarter", "ImmutableDownstreamBinding", "TemporalAttachmentConflict",
           "TemporalExactRunBinding", "TemporalExecutionSnapshot", "TemporalStartIntent",
           "TemporalStartStore", "TemporalStartUncertain", "exact_workflow_handle",
           "payload_digest", "validate_exact_binding", "validate_start_identity"]
