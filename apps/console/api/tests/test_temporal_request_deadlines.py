"""Whole-request Temporal budgets retain ownership while bounding native reads.

Hermetic: the event-loop clock is fake and only moves when a probe spends it, so
deadlines and fan-out are asserted structurally, never against wall-clock time.
"""
import asyncio
from datetime import UTC, datetime, timedelta
from types import SimpleNamespace

import pytest
from fastapi import FastAPI, HTTPException
from fastapi.testclient import TestClient

from aigp_console_api import temporal_routes
from aigp_console_api.state import ConsoleState
from aigp_console_api.temporal_connections import (
    ApprovedTemporalConnectionProfile,
    ApprovedTemporalReadProvider,
)
from aigp_console_api.temporal_contracts import (
    Observation,
    Observed,
    ReleaseIdentity,
    TemporalNamespaceBinding,
    TemporalQueueBinding,
    TemporalServiceBinding,
    TemporalWorkflowView,
)
from aigp_console_api.temporal_services import MemoryTemporalInventory, TemporalOperationsService

APP = "application:generic"
ENV = "environment:test"
PARAMS = {"application_ref": APP, "environment": ENV}
DIGEST = "sha256:" + "a" * 64
BUDGET = 18  # production NATIVE_READ_BUDGET_SECONDS; spent on the fake clock only


class FakeClockLoop(asyncio.SelectorEventLoop):
    """Loop time is real time plus explicit advances; timers fire on the advanced clock."""
    advanced = 0.0

    def time(self):
        return super().time() + self.advanced

    def advance(self, seconds):
        self.advanced += seconds


def client(app):
    return TestClient(app, backend_options={"loop_factory": FakeClockLoop})


def profile(index=0):
    def secret(name):
        return {"secret_arn": f"arn:aws:secretsmanager:us-west-2:123456789012:secret:{name}-AbCdEf",
                "version_id": "a" * 32}
    return ApprovedTemporalConnectionProfile(
        connection_profile_ref=f"connection:{index}", namespace_name=f"namespace-{index}",
        address="temporal.example:7233", server_name="temporal.example", region="us-west-2",
        server_ca=secret("ca"), client_certificate=secret("cert"), client_private_key=secret("key"),
        allowed_workflow_types=("GenericWorkflow",), approval_ref="approval:1",
        verification_ref="verification:1", timeout_seconds=30)


class NativeProbe:
    """Unreachable endpoint: once `fan_out` reads are in flight together it spends
    `spend` seconds of the fake clock, then only cancellation ends each read."""

    def __init__(self, fan_out=1, spend=BUDGET + 1):
        self.fan_out = fan_out
        self.spend = spend
        self.calls = 0
        self.active = 0
        self.maximum = 0
        self.cancelled = 0
        self.fail = False

    async def read(self, *args, **kwargs):
        self.calls += 1
        self.active += 1
        self.maximum = max(self.maximum, self.active)
        try:
            if self.fail:
                raise RuntimeError("private-native-payload-and-secret")
            if self.active == self.fan_out:
                asyncio.get_running_loop().advance(self.spend)
            await asyncio.sleep(3 * BUDGET)
        except asyncio.CancelledError:
            self.cancelled += 1
            raise
        finally:
            self.active -= 1


def workspace(count=1, queues=1):
    def resolve(application, environment):
        if (application, environment) != (APP, ENV):
            raise HTTPException(404, "Scope not available")
        return APP
    service = TemporalOperationsService(MemoryTemporalInventory(), resolve)
    probe = NativeProbe()
    for index in range(count):
        queue_refs = tuple(f"queue:{index}-{q}" for q in range(queues))
        service.register(TemporalServiceBinding(
            platform_application_ref=APP, environment=ENV, service_binding_ref=f"service:{index}",
            owner_ref="owner:platform", ownership="shared", provider_profile_ref="provider:temporal",
            connection_profile_ref=f"connection:{index}", revision=1, effective_snapshot_ref="snapshot:1",
            effective_snapshot_digest=DIGEST, namespace_binding_refs=(f"namespace:{index}",),
            capability_observation_ref="capability:1"), "service", f"service:{index}")
        service.register(TemporalNamespaceBinding(
            platform_application_ref=APP, environment=ENV, namespace_binding_ref=f"namespace:{index}",
            service_binding_ref=f"service:{index}", namespace_name=f"namespace-{index}",
            authorization_profile_ref="authorization:1", starter_identity_ref="starter:1",
            worker_identity_refs=("worker:1",), queue_binding_refs=queue_refs,
            retention_policy_ref="retention:1", codec_policy_ref="codec:1",
            aggregate_scope="ownership_ledger", revision=1), "namespace", f"namespace:{index}")
        for ref in queue_refs:
            service.register(TemporalQueueBinding(
                platform_application_ref=APP, environment=ENV, queue_binding_ref=ref,
                namespace_binding_ref=f"namespace:{index}", service_binding_ref=f"service:{index}",
                queue_name=f"work-{ref}", task_types=("workflow", "activity")), "queue", ref)
        service.providers[f"connection:{index}"] = SimpleNamespace(
            namespace_name=f"namespace-{index}", service=probe.read, queue=probe.read,
            describe=probe.read, metadata=probe.read, history=probe.read)
    now = datetime.now(UTC)
    observation = Observation(source_ref="source:registered", observed_at=now,
                              expires_at=now + timedelta(minutes=1), availability="available")
    service.register(TemporalWorkflowView(
        platform_application_ref=APP, environment=ENV, execution_binding_ref="execution:0",
        service_binding_ref="service:0", namespace_binding_ref="namespace:0",
        workflow_id="generic-workflow", run_id="exact-run", workflow_type="GenericWorkflow",
        native_status=Observed(value="running", observation=observation),
        domain_state=Observed(value="waiting", observation=observation),
        snapshot_ref="snapshot:1", snapshot_digest=DIGEST, release=ReleaseIdentity()),
        "execution", "execution:0")
    app = FastAPI()
    app.state.temporal_service = service
    temporal_routes.register_temporal_routes(app, ConsoleState())
    return app, service, probe


def test_budget_is_the_production_value():
    assert temporal_routes.NATIVE_READ_BUDGET_SECONDS == BUDGET


def test_multiple_unreachable_approved_profiles_share_deadline_and_fanout(monkeypatch):
    pytest.importorskip("temporalio", reason="needs the optional temporal extra (uv sync --all-extras)")
    app, service, probe = workspace(count=12)
    probe.fan_out = temporal_routes.MAX_NATIVE_READ_CONCURRENCY
    deadlines = []
    native_read = temporal_routes._native_read

    async def spy(operation, *, deadline=None):
        deadlines.append(deadline)
        return await native_read(operation, deadline=deadline)
    monkeypatch.setattr(temporal_routes, "_native_read", spy)
    for index in range(12):
        service.providers[f"connection:{index}"] = ApprovedTemporalReadProvider(
            profile(index), secret_reader=SimpleNamespace(read=lambda reference: b"test-material"),
            client_connector=probe.read)
    response = client(app).get("/v1/operations/temporal/services", params=PARAMS)
    assert response.status_code == 200
    assert len(response.json()) == 12
    # All 12 reads are bounded by one deadline; 8 start together, and once that
    # deadline passes the 4 queued profiles never reach Connect with a second budget.
    assert len(deadlines) == 12 and len(set(deadlines)) == 1 and None not in deadlines
    assert probe.calls == probe.maximum == probe.cancelled == 8
    assert probe.active == 0
    for item in response.json():
        assert item["owner_ref"] == "owner:platform"
        assert len(item["namespaces"]) == 1
        assert item["connection"]["value"] is None
        assert item["connection"]["observation"]["availability"] == "unavailable"
        assert item["observed_versions"]["value"] is None
    assert "test-material" not in response.text and "temporal.example" not in response.text


@pytest.mark.parametrize("endpoint", [
    "/namespaces/namespace:0/queues", "/queues/queue:0-0",
])
def test_queue_task_types_have_one_response_budget(endpoint):
    app, _, probe = workspace(queues=12)
    expected = 24 if endpoint.startswith("/namespaces") else 2
    probe.fan_out = min(expected, 8)
    response = client(app).get("/v1/operations/temporal" + endpoint, params=PARAMS)
    assert response.status_code == 200
    assert len(response.json()) == expected
    assert probe.calls == probe.cancelled == min(expected, 8)
    assert probe.maximum == min(expected, 8) and probe.active == 0
    assert all(item["backlog_count"]["value"] is None and item["coverage"] == "unavailable"
               for item in response.json())
    assert all(item["backlog_count"]["observation"]["availability"] == "unavailable"
               for item in response.json())


@pytest.mark.parametrize(("endpoint", "status"), [
    ("/services/service:0", 200),
    ("/executions/execution:0", 200),
    ("/executions/execution:0/history", 503),
    ("/executions/execution:0/metadata", 503),
])
def test_exact_native_reads_share_whole_connection_and_rpc_deadline(endpoint, status):
    app, _, probe = workspace()
    response = client(app).get("/v1/operations/temporal" + endpoint, params=PARAMS)
    assert response.status_code == status
    assert probe.calls == probe.cancelled == 1
    if endpoint == "/executions/execution:0":
        assert response.json()["run_id"] == "exact-run"
        assert response.json()["native_status"]["value"] is None
        assert response.json()["native_status"]["observation"]["availability"] == "unavailable"


@pytest.mark.parametrize("endpoint", [
    "/services", "/services/service:0", "/namespaces/namespace:0/queues",
    "/queues/queue:0-0", "/executions/execution:0", "/executions/execution:0/history",
    "/executions/execution:0/metadata",
])
def test_native_permission_denial_precedes_all_provider_io(endpoint):
    app, _, probe = workspace()
    response = client(app).get("/v1/operations/temporal" + endpoint, params=PARAMS,
                                   headers={"x-aigp-actions": "build:read"})
    assert response.status_code == 403
    assert probe.calls == 0


def test_all_service_ownership_preflights_finish_before_first_provider_call():
    app, service, probe = workspace(count=2)
    service.providers["connection:1"].namespace_name = "foreign-namespace"
    response = client(app).get("/v1/operations/temporal/services", params=PARAMS)
    assert response.status_code == 409
    assert probe.calls == 0


def test_connect_and_rpc_cannot_each_spend_a_new_budget_or_reuse_native_clients():
    pytest.importorskip("temporalio", reason="needs the optional temporal extra (uv sync --all-extras)")
    app, service, _ = workspace()
    loops = []
    clients = []
    # Connect spends 10 s and the RPC 9 s: only one shared 18 s budget expires.
    rpc = NativeProbe(spend=BUDGET - 9)
    async def connect(*args, **kwargs):
        loops.append(asyncio.get_running_loop())
        loops[-1].advance(10)
        native = SimpleNamespace(namespace="namespace-0",
            get_workflow_handle=lambda *args, **kwargs: SimpleNamespace(describe=rpc.read))
        clients.append(native)
        return native
    service.providers["connection:0"] = ApprovedTemporalReadProvider(
        profile(), secret_reader=SimpleNamespace(read=lambda reference: b"test-material"),
        client_connector=connect)
    test_client = client(app)
    for _ in range(2):
        response = test_client.get("/v1/operations/temporal/executions/execution:0", params=PARAMS)
        assert response.status_code == 200
        assert response.json()["native_status"]["value"] is None
    assert len(clients) == rpc.calls == rpc.cancelled == 2
    assert loops[0] is not loops[1] and clients[0] is not clients[1]


@pytest.mark.parametrize("endpoint", [
    "/services", "/queues/queue:0-0", "/executions/execution:0",
    "/executions/execution:0/history", "/executions/execution:0/metadata",
])
def test_failed_native_reads_are_typed_and_do_not_reflect_provider_payload(endpoint):
    app, _, probe = workspace()
    probe.fail = True
    response = client(app).get("/v1/operations/temporal" + endpoint, params=PARAMS)
    assert response.status_code in (200, 503)
    assert "private-native-payload-and-secret" not in response.text
    if response.status_code == 503:
        assert set(response.json()["detail"]) == {"code", "message"}


def test_secret_reader_uses_single_attempt_bounded_transport(monkeypatch):
    import boto3
    calls = []
    def client(name, **options):
        calls.append((name, options))
        return object()
    monkeypatch.setattr(boto3, "client", client)
    ApprovedTemporalReadProvider(profile())
    name, options = calls[0]
    assert name == "secretsmanager"
    assert options["config"].connect_timeout == 2
    assert options["config"].read_timeout == 3
    assert options["config"].retries == {"total_max_attempts": 1}
