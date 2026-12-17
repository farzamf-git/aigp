"""Exact Temporal start attachments: canonical input digests, run binding, and the DynamoDB start store."""

from datetime import UTC, datetime
from types import SimpleNamespace
from unittest.mock import AsyncMock

import pytest
from pydantic import ValidationError

from agentic_harness.execution.durable.temporal.attachment_store import DynamoTemporalStartStore
from agentic_harness.execution.durable.temporal.attachments import (
    ExactTemporalStarter,
    TemporalAttachmentConflict,
    TemporalExactRunBinding,
    TemporalExecutionSnapshot,
    TemporalStartIntent,
    TemporalStartUncertain,
    payload_digest,
)
from agentic_harness_testing.aws_shapes import shaped

DIGEST = "sha256:" + "a" * 64


def snapshot(**updates):
    """A valid execution snapshot with `updates` applied."""
    value = dict(
        snapshot_ref="snapshot:1", platform_application_ref="application:sample",
        environment="environment:test", effective_control_digest=DIGEST,
        configuration_digest=DIGEST, contract_manifest_digest=DIGEST,
        source_revision="source:1", release_ref="release:1", sdk_release_ref="sdk:1",
        namespace_binding_ref="namespace:1", namespace_name="sample",
        queue_binding_ref="queue:1", task_queue="sample-queue", workflow_type="SampleWorkflow",
        worker_deployment_ref="deployment:1", worker_deployment_name="sample-worker", worker_build_id="build-1",
        worker_image_digest=DIGEST, worker_versioning_behavior="pinned",
        worker_verification_ref="verification:worker", codec_policy_ref="codec:1",
        created_at=datetime.now(UTC))
    value.update(updates)
    return TemporalExecutionSnapshot.model_validate(value)


def intent(snap, **updates):
    """A valid start intent for `snap` with `updates` applied."""
    value = dict(intent_ref="intent:1", platform_application_ref=snap.platform_application_ref,
        environment=snap.environment, execution_ref="execution:1", workflow_id="sample-1",
        workflow_type=snap.workflow_type, namespace_name=snap.namespace_name,
        task_queue=snap.task_queue, payload_digest=payload_digest({"request_ref": "request:1"}),
        snapshot_ref=snap.snapshot_ref, snapshot_digest=snap.digest,
        authority_ref="authority:1", authority_revision=1, operation_ref="operation:1",
        effect_ref="effect:1", execution_grant_ref="grant:1", created_at=datetime.now(UTC))
    value.update(updates)
    return TemporalStartIntent.model_validate(value)


class Store:
    """In-memory start store that checks revisions on each transition."""

    def __init__(self):
        self.intent = None
        self.run = None
        self.transitions = []

    async def reserve(self, value):
        """Keep the first reserved intent and return it."""
        self.intent = self.intent or value.detached()
        return self.intent.detached()

    async def binding(self, value):
        """Return the registered run binding, if any."""
        return self.run.detached() if self.run else None

    async def transition(self, value, state):
        """Move the intent to `state` and bump its revision."""
        assert value.revision == self.intent.revision
        self.transitions.append(state)
        self.intent = value.model_copy(update={"state": state, "revision": value.revision + 1}).detached()
        return self.intent

    async def register(self, value, binding):
        """Store the run binding and mark the intent run_registered."""
        assert value.revision == self.intent.revision
        self.run = binding.detached()
        await self.transition(value, "run_registered")
        return self.run


def client(*, start_error=None):
    """Fake Temporal client whose start returns one running workflow handle."""
    description = SimpleNamespace(id="sample-1", run_id="run-1", workflow_type="SampleWorkflow", status=SimpleNamespace(name="RUNNING"))
    handle = SimpleNamespace(run_id="run-1", result_run_id="run-1", describe=AsyncMock(return_value=description))
    return SimpleNamespace(namespace="sample",
        start_workflow=AsyncMock(return_value=handle, side_effect=start_error),
        get_workflow_handle=lambda workflow_id, *, run_id: handle)


@pytest.mark.asyncio
async def test_native_run_is_registered_and_retry_reads_exact_run_without_restart():
    pytest.importorskip("temporalio", reason="needs the optional temporal extra (uv sync --all-extras)")
    snap = snapshot()
    start = intent(snap)
    store = Store()
    authorize, verify = AsyncMock(), AsyncMock()
    starter = ExactTemporalStarter(store, authorize=authorize, verify_snapshot=verify)
    native = client()
    result = await starter.start(native, start, snap, {"request_ref": "request:1"})
    assert result.run_id == "run-1"
    assert result.snapshot_digest == snap.digest
    assert store.transitions == ["dispatch_recorded", "run_registered"]
    assert native.start_workflow.call_args.kwargs["id_reuse_policy"].name == "REJECT_DUPLICATE"
    override = native.start_workflow.call_args.kwargs["versioning_override"]
    assert override.version.deployment_name == snap.worker_deployment_name
    assert override.version.build_id == snap.worker_build_id
    assert authorize.await_count == 5
    assert await starter.start(native, start, snap, {"request_ref": "request:1"}) == result
    assert native.start_workflow.await_count == 1


@pytest.mark.asyncio
async def test_lost_start_reply_leaves_permanent_dispatch_fence():
    pytest.importorskip("temporalio", reason="needs the optional temporal extra (uv sync --all-extras)")
    snap = snapshot()
    start = intent(snap)
    store = Store()
    native = client(start_error=TimeoutError())
    starter = ExactTemporalStarter(store, authorize=AsyncMock(), verify_snapshot=AsyncMock())
    with pytest.raises(TemporalStartUncertain):
        await starter.start(native, start, snap, {"request_ref": "request:1"})
    assert store.intent.state == "uncertain"
    with pytest.raises(TemporalStartUncertain):
        await starter.start(native, start, snap, {"request_ref": "request:1"})
    assert native.start_workflow.await_count == 1


@pytest.mark.asyncio
async def test_authority_revoked_during_dispatch_journal_prevents_native_start():
    pytest.importorskip("temporalio", reason="needs the optional temporal extra (uv sync --all-extras)")
    snap = snapshot()
    start = intent(snap)
    store = Store()
    native = client()
    authorize = AsyncMock(side_effect=[None, None, None, PermissionError()])
    starter = ExactTemporalStarter(store, authorize=authorize, verify_snapshot=AsyncMock())
    with pytest.raises(TemporalStartUncertain):
        await starter.start(native, start, snap, {"request_ref": "request:1"})
    assert store.intent.state == "uncertain"
    assert native.start_workflow.await_count == 0


@pytest.mark.parametrize("payload", [
    {1: "ambiguous"},
    {"value": float("nan")},
    {"value": float("inf")},
    {"value": "\ud800"},
])
def test_input_digest_rejects_noncanonical_or_nonfinite_values(payload):
    with pytest.raises(ValueError):
        payload_digest(payload)


@pytest.mark.asyncio
async def test_auto_upgrade_dispatches_only_an_explicit_verified_behavior():
    pytest.importorskip("temporalio", reason="needs the optional temporal extra (uv sync --all-extras)")
    snap = snapshot(worker_versioning_behavior="auto_upgrade",
                    replay_verification_refs=("verification:replay",))
    native = client()
    starter = ExactTemporalStarter(Store(), authorize=AsyncMock(), verify_snapshot=AsyncMock())
    await starter.start(native, intent(snap), snap, {"request_ref": "request:1"})
    from temporalio.common import AutoUpgradeVersioningOverride
    assert isinstance(native.start_workflow.call_args.kwargs["versioning_override"],
                      AutoUpgradeVersioningOverride)


@pytest.mark.asyncio
async def test_caller_input_mutation_during_authorization_cannot_change_dispatch():
    pytest.importorskip("temporalio", reason="needs the optional temporal extra (uv sync --all-extras)")
    snap = snapshot()
    native = client()
    payload = {"request_ref": "request:1"}
    async def authorize(_):
        payload["request_ref"] = "changed-during-authorization"
    starter = ExactTemporalStarter(Store(), authorize=authorize, verify_snapshot=AsyncMock())
    await starter.start(native, intent(snap), snap, payload)
    assert native.start_workflow.call_args.args[1] == {"request_ref": "request:1"}


@pytest.mark.asyncio
async def test_changed_snapshot_input_namespace_or_authority_blocks_before_dispatch():
    pytest.importorskip("temporalio", reason="needs the optional temporal extra (uv sync --all-extras)")
    snap = snapshot()
    start = intent(snap)
    store = Store()
    native = client()
    starter = ExactTemporalStarter(store, authorize=AsyncMock(), verify_snapshot=AsyncMock())
    with pytest.raises(TemporalAttachmentConflict):
        await starter.start(native, start, snap, {"request_ref": "different"})
    native.namespace = "other"
    with pytest.raises(TemporalAttachmentConflict):
        await starter.start(native, start, snap, {"request_ref": "request:1"})
    native.namespace = "sample"
    starter.authorize.side_effect = PermissionError()
    with pytest.raises(PermissionError):
        await starter.start(native, start, snap, {"request_ref": "request:1"})
    assert native.start_workflow.await_count == 0
    assert store.intent is None


def test_auto_upgrade_requires_replay_and_exact_run_never_allows_latest():
    value = snapshot().model_dump(mode="json")
    value["worker_versioning_behavior"] = "auto_upgrade"
    with pytest.raises(ValidationError):
        TemporalExecutionSnapshot.model_validate(value)
    value["replay_verification_refs"] = ["replay:approved"]
    assert TemporalExecutionSnapshot.model_validate(value).worker_versioning_behavior == "auto_upgrade"
    with pytest.raises(ValidationError):
        TemporalExactRunBinding(execution_binding_ref="binding:1")


@pytest.mark.asyncio
async def test_scope_and_invalid_transition_fail_before_native_dynamodb():
    native = SimpleNamespace(get_item=lambda **kwargs: pytest.fail("no read expected"),
                             transact_write_items=lambda **kwargs: pytest.fail("no write expected"))
    store = DynamoTemporalStartStore(native, table_name="owned", platform_application_ref="application:sample", environment="environment:test")
    value = intent(snapshot())
    with pytest.raises(TemporalAttachmentConflict):
        await store.reserve(value.model_copy(update={"environment": "environment:other"}))
    with pytest.raises(TemporalAttachmentConflict):
        await store.transition(value, "run_registered")


@pytest.mark.asyncio
async def test_actual_dynamodb_conditional_transactions_and_no_scan():
    items = {}
    calls = []
    @shaped("dynamodb")
    class Native:
        def get_item(self, **request):
            calls.append(("get", request))
            key = tuple(request["Key"][x]["S"] for x in ("pk", "sk"))
            return {"Item": items[key]} if key in items else {}
        def transact_write_items(self, **request):
            calls.append(("transaction", request))
            for write in request["TransactItems"]:
                item = write["Put"]["Item"]
                items[(item["pk"]["S"], item["sk"]["S"])] = item
    store = DynamoTemporalStartStore(Native(), table_name="owned", platform_application_ref="application:sample", environment="environment:test")
    value = intent(snapshot())
    saved = await store.reserve(value)
    assert saved == value
    assert len(calls[1][1]["TransactItems"]) == 2
    dispatched = await store.transition(saved, "dispatch_recorded")
    assert dispatched.revision == 2
    assert calls[-1][1]["TransactItems"][0]["Put"]["ExpressionAttributeValues"] == {":expected": {"N": "1"}}
    assert (await store.reserve(value)).state == "dispatch_recorded"
    assert all(kind in {"get", "transaction"} for kind, _ in calls)


def test_pinned_codec_version_is_explicit_and_wrong_readback_is_rejected():
    import base64

    from agentic_harness.execution.durable.temporal.codec import resolve_pinned_aes_key
    arn = "arn:aws:secretsmanager:us-west-2:123456789012:secret:codec-AbCdEf"
    version = "a" * 32
    calls = []
    def read(**kwargs):
        calls.append(kwargs)
        return {"ARN": arn, "VersionId": version, "SecretString": base64.b64encode(b"x" * 32).decode()}
    native = SimpleNamespace(get_secret_value=read)
    assert resolve_pinned_aes_key(client=native, secret_arn=arn, version_id=version) == b"x" * 32
    assert calls == [{"SecretId": arn, "VersionId": version}]
    native.get_secret_value = lambda **kwargs: {"ARN": arn, "VersionId": "b" * 32, "SecretString": "ignored"}
    with pytest.raises(ValueError):
        resolve_pinned_aes_key(client=native, secret_arn=arn, version_id=version)
