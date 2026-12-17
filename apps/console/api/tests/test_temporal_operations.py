from datetime import UTC, datetime, timedelta

import pytest
from fastapi import FastAPI, HTTPException
from fastapi.testclient import TestClient
from pydantic import ValidationError

from aigp_console_api.auth import DevelopmentPrincipalResolver, resolve_principal
from aigp_console_api.state import ConsoleState
from aigp_console_api.temporal_contracts import (
    Availability,
    Observation,
    Observed,
    RampingRouting,
    ReleaseIdentity,
    RoutingPlanCommand,
    TemporalAggregateView,
    TemporalHistoryEvent,
    TemporalHistoryPage,
    TemporalMetricSeries,
    TemporalNamespaceBinding,
    TemporalServiceBinding,
    TemporalWorkflowView,
)
from aigp_console_api.temporal_routes import register_temporal_routes
from aigp_console_api.temporal_services import MemoryTemporalInventory, TemporalOperationsService

APP = "application:sample"
ENV = "environment:development"
DIGEST = "sha256:" + "a" * 64
NOW = datetime.now(UTC)


def observation():
    return Observation(source_ref="verified:provider", observed_at=NOW, expires_at=NOW + timedelta(minutes=1), availability="available")


def run():
    return TemporalWorkflowView(platform_application_ref=APP, environment=ENV, execution_binding_ref="execution:1", service_binding_ref="service:1", namespace_binding_ref="namespace:1", workflow_id="sample-workflow-1", run_id="run-1", workflow_type="SampleWorkflow", native_status=Observed(value="running", observation=observation()), domain_state=Observed(value="waiting", observation=observation()), snapshot_ref="snapshot:1", snapshot_digest=DIGEST, release=ReleaseIdentity())


def setup():
    store = MemoryTemporalInventory()
    def resolver(app, environment):
        if (app, environment) != (APP, ENV):
            raise HTTPException(404, "not available")
        return APP
    service = TemporalOperationsService(store, resolver)
    service.register(TemporalServiceBinding(platform_application_ref=APP, environment=ENV, service_binding_ref="service:1", owner_ref="owner:platform", ownership="shared", provider_profile_ref="provider:temporal", connection_profile_ref="connection:1", revision=1, effective_snapshot_ref="snapshot:1", effective_snapshot_digest=DIGEST, namespace_binding_refs=("namespace:1",), capability_observation_ref="capability:1"), "service", "service:1")
    service.register(TemporalNamespaceBinding(platform_application_ref=APP, environment=ENV, namespace_binding_ref="namespace:1", service_binding_ref="service:1", namespace_name="sample-namespace", authorization_profile_ref="authorization:1", starter_identity_ref="starter:1", worker_identity_refs=("worker:1",), queue_binding_refs=(), retention_policy_ref="retention:1", codec_policy_ref="codec:1", aggregate_scope="ownership_ledger", revision=1), "namespace", "namespace:1")
    service.register(run(), "execution", "execution:1")
    app = FastAPI()
    app.state.temporal_service = service
    register_temporal_routes(app, ConsoleState())
    return app, service


@pytest.mark.parametrize("value", [True, "10", float("nan"), float("inf"), -1, 101])
def test_routing_strict_number(value):
    with pytest.raises(ValidationError):
        RampingRouting(mode="ramping", build_id="approved-build", percentage=value)


def test_unsupported_raw_provider_fields():
    with pytest.raises(ValidationError):
        RoutingPlanCommand(schema_version="aigp.onboarding.v1", subject_ref="service:1", expected_revision=1, payload={"namespace_binding_ref": "namespace:1", "worker_deployment_ref": "worker:1", "candidate_ref": "candidate:1", "routing": {"mode": "current", "build_id": "build-1", "allow_no_pollers": True}, "reason_code": "CANARY_CERTIFIED_RELEASE"})


def test_unavailable_is_not_zero_and_future_expiry():
    with pytest.raises(ValidationError):
        Observed[int](value=0, observation=Observation(source_ref="source:1", availability="unavailable", reason_code="NO_SOURCE"))
    with pytest.raises(ValidationError):
        Observation(source_ref="source:1", availability="available", observed_at=NOW, expires_at=NOW)
    assert observation().current(NOW + timedelta(minutes=2)).availability is Availability.STALE


def test_partial_counts_and_pii_metric_labels_denied():
    with pytest.raises(ValidationError):
        TemporalAggregateView(platform_application_ref=APP, environment=ENV, namespace_binding_ref="namespace:1", method="authoritative_ownership_projection", counts={"running": 2}, coverage="partial", observation=observation())
    with pytest.raises(ValidationError):
        TemporalMetricSeries(platform_application_ref=APP, environment=ENV, binding_ref="namespace:1", metric_key="workflow_count", source_schema_ref="metrics:1", unit="count", labels={"case_id": "private-customer"}, window_start=NOW - timedelta(minutes=1), window_end=NOW, interval_seconds=30, points=(), sample_count=0, aggregation="gauge", observation=observation())


def test_history_requires_exact_identity_and_no_raw_body():
    with pytest.raises(ValidationError):
        TemporalHistoryEvent(execution_binding_ref="execution:1", event_id=1, event_type="WORKFLOW_STARTED", event_time=NOW, payload={"ssn": "not-allowed"})
    with pytest.raises(ValidationError):
        TemporalHistoryPage(platform_application_ref=APP, environment=ENV, execution_binding_ref="execution:1", items=(TemporalHistoryEvent(execution_binding_ref="execution:2", event_id=1, event_type="WORKFLOW_STARTED", event_time=NOW),), has_more=False, coverage="complete", observation=observation())


def test_missing_query_scope_and_permission_denied_before_provider():
    app, service = setup()
    client = TestClient(app)
    assert client.get("/v1/operations/temporal/services").status_code == 422
    response = client.get("/v1/operations/temporal/executions/execution:1/history", params={"application_ref": APP, "environment": ENV}, headers={"x-aigp-actions": "fleet:read"})
    assert response.status_code == 403
    response = client.get("/v1/operations/temporal/services/service:1", params={"application_ref": "application:other", "environment": ENV})
    assert response.status_code == 404
    response = client.get("/v1/operations/temporal/services", params={"application_ref": APP, "environment": ENV})
    assert response.status_code == 200
    assert response.json()[0]["connection"]["value"] is None
    assert "address" not in response.text
    response = client.get("/v1/operations/temporal/services",
        params={"application_ref": APP, "environment": ENV},
        headers={"x-aigp-actions": "build:read"})
    assert response.status_code == 403


@pytest.mark.asyncio
async def test_cursor_is_bound_to_identity_query_and_scope():
    _, service = setup()
    resolver = DevelopmentPrincipalResolver()
    alice = await resolver(subject="alice")
    bob = await resolver(subject="bob")
    cursor = service.cursor(alice, APP, ENV, "history", "execution:1", 25, "secret-provider-token")
    assert service.cursor_token(alice, APP, ENV, cursor, "history", "execution:1", 25) == "secret-provider-token"
    for principal, execution, limit in [(bob, "execution:1", 25), (alice, "execution:2", 25), (alice, "execution:1", 100)]:
        with pytest.raises(HTTPException) as caught:
            service.cursor_token(principal, APP, ENV, cursor, "history", execution, limit)
        assert caught.value.status_code == 403


def test_business_disclosure_and_native_ui_link_stay_closed():
    app, _ = setup()
    client = TestClient(app)
    params = {"application_ref": APP, "environment": ENV}
    response = client.get("/v1/operations/temporal/executions/execution:1/human-work", params=params)
    assert response.status_code == 403
    response = client.get("/v1/operations/temporal/executions/execution:1/links", params=params)
    assert response.status_code == 200
    assert all(x["url"] is None for x in response.json())


def test_execution_binding_conflict_is_not_masked_as_unavailable():
    app, service = setup()
    service.providers["connection:1"] = type("Provider", (), {"namespace_name": "other"})()
    response = TestClient(app).get("/v1/operations/temporal/executions/execution:1", params={"application_ref": APP, "environment": ENV})
    assert response.status_code == 409


def test_stale_and_future_observations_cannot_certify_current_health():
    from aigp_console_api.temporal_services import current_projection
    row = run()
    expired = current_projection(row, NOW + timedelta(minutes=2))
    assert expired.native_status.observation.availability is Availability.STALE
    assert expired.native_status.value == "running"
    future = Observation(source_ref="provider:1", observed_at=NOW + timedelta(minutes=1),
                         expires_at=NOW + timedelta(minutes=2), availability="available")
    assert future.current(NOW).reason_code == "SOURCE_CLOCK_INVALID"


@pytest.mark.asyncio
async def test_native_query_projection_is_configured_and_never_serializes_arbitrary_fields():
    from types import SimpleNamespace
    from unittest.mock import AsyncMock

    from aigp_console_api.temporal_providers import (
        NativeTemporalReadAdapter,
        TemporalSourceUnavailable,
    )
    query = AsyncMock(return_value={"safe_status": "paused", "ssn": "private", "rationale": "private"})
    description = SimpleNamespace(id=run().workflow_id, run_id=run().run_id,
        workflow_type=run().workflow_type, status=SimpleNamespace(name="RUNNING"),
        start_time=NOW, close_time=None)
    handle = SimpleNamespace(query=query, describe=AsyncMock(return_value=description))
    client = SimpleNamespace(namespace="sample", get_workflow_handle=lambda *args, **kwargs: handle)
    adapter = NativeTemporalReadAdapter(client, namespace_name="sample")
    with pytest.raises(TemporalSourceUnavailable):
        await adapter.metadata(run())
    assert query.await_count == 0
    adapter = NativeTemporalReadAdapter(client, namespace_name="sample",
        metadata_query_name="public_status", metadata_state_field="safe_status",
        metadata_state_codes=frozenset({"paused", "finished"}))
    assert await adapter.metadata(run()) == {"state": "paused"}
    assert query.call_args.args == ("public_status",)
    assert handle.describe.await_count == 1
    query.return_value = {"safe_status": {"raw": "unapproved-object"}}
    with pytest.raises(TemporalSourceUnavailable):
        await adapter.metadata(run())
    description.workflow_type = "UnapprovedWorkflow"
    from aigp_console_api.temporal_providers import TemporalBindingMismatch
    with pytest.raises(TemporalBindingMismatch):
        await adapter.metadata(run())
    assert query.await_count == 2


@pytest.mark.asyncio
async def test_native_enhanced_queue_statistics_are_not_invented_and_shared_counts_withheld():
    pytest.importorskip("temporalio", reason="needs the optional temporal extra (uv sync --all-extras)")
    from types import SimpleNamespace
    from unittest.mock import AsyncMock

    from google.protobuf.duration_pb2 import Duration
    from temporalio.api.enums.v1 import TaskQueueType
    from temporalio.api.taskqueue.v1 import (
        PollerInfo,
        TaskQueueStats,
        TaskQueueTypeInfo,
        TaskQueueVersionInfo,
    )
    from temporalio.api.workflowservice.v1 import DescribeTaskQueueResponse

    from aigp_console_api.temporal_contracts import TemporalQueueBinding
    from aigp_console_api.temporal_providers import NativeTemporalReadAdapter
    kind = TaskQueueType.TASK_QUEUE_TYPE_WORKFLOW
    response = DescribeTaskQueueResponse(versions_info={"build-1": TaskQueueVersionInfo(types_info={
        kind: TaskQueueTypeInfo(stats=TaskQueueStats(approximate_backlog_count=4,
            approximate_backlog_age=Duration(seconds=7), tasks_add_rate=2, tasks_dispatch_rate=3),
            pollers=[PollerInfo(identity="private-hostname")])})})
    call = AsyncMock(return_value=response)
    client = SimpleNamespace(namespace="sample", workflow_service=SimpleNamespace(describe_task_queue=call))
    adapter = NativeTemporalReadAdapter(client, namespace_name="sample")
    binding = TemporalQueueBinding(platform_application_ref=APP, environment=ENV,
        queue_binding_ref="queue:1", namespace_binding_ref="namespace:1", service_binding_ref="service:1",
        queue_name="sample-queue", task_types=("workflow", "activity"))
    withheld = await adapter.queue(binding, "workflow")
    assert withheld.backlog_count.value is None
    assert call.await_count == 0
    result = await adapter.queue(binding, "workflow", isolated=True)
    assert result.backlog_count.value == 4
    assert result.oldest_age_seconds.value == 7
    assert result.growth_per_second.value == -1
    assert result.coverage == "partial"
    assert result.pollers[0].join_state == "unjoined"
    assert "private-hostname" not in result.model_dump_json()
    assert call.call_args.args[0].namespace == "sample"
    call.return_value = DescribeTaskQueueResponse()
    omitted = await adapter.queue(binding, "activity", isolated=True)
    assert omitted.backlog_count.value is None


def test_approved_secret_reader_rejects_unpinned_credentials_and_readback_mismatch():
    from types import SimpleNamespace

    from aigp_console_api.temporal_connections import PinnedSecretReader, SecretVersionReference
    from aigp_console_api.temporal_providers import TemporalSourceUnavailable
    reference = SecretVersionReference(secret_arn="arn:aws:secretsmanager:us-west-2:123456789012:secret:ca-AbCdEf", version_id="a" * 32)
    calls = []
    def get(**kwargs):
        calls.append(kwargs)
        return {"ARN": reference.secret_arn, "VersionId": reference.version_id, "SecretString": "public-test-pem"}
    reader = PinnedSecretReader(SimpleNamespace(get_secret_value=get))
    assert reader.read(reference) == b"public-test-pem"
    assert calls == [{"SecretId": reference.secret_arn, "VersionId": reference.version_id}]
    reader.client = SimpleNamespace(get_secret_value=lambda **kwargs: {"ARN": reference.secret_arn, "VersionId": "b" * 32, "SecretString": "ignored"})
    with pytest.raises(TemporalSourceUnavailable):
        reader.read(reference)


@pytest.mark.asyncio
async def test_approved_mtls_provider_uses_versioned_material_without_public_credentials():
    pytest.importorskip("temporalio", reason="needs the optional temporal extra (uv sync --all-extras)")
    from types import SimpleNamespace
    from unittest.mock import AsyncMock

    from aigp_console_api.temporal_connections import (
        ApprovedTemporalConnectionProfile,
        ApprovedTemporalReadProvider,
    )
    def secret(kind):
        return {"secret_arn": f"arn:aws:secretsmanager:us-west-2:123456789012:secret:{kind}-AbCdEf", "version_id": "a" * 32}
    profile = ApprovedTemporalConnectionProfile(connection_profile_ref="connection:1",
        namespace_name="sample", address="temporal.internal:7233", server_name="temporal.internal",
        region="us-west-2", server_ca=secret("ca"), client_certificate=secret("cert"),
        client_private_key=secret("key"), allowed_workflow_types=("SampleWorkflow",),
        approval_ref="approval:1", verification_ref="verification:1")
    reader = SimpleNamespace(read=lambda ref: ref.secret_arn.encode())
    description = SimpleNamespace(id="sample-workflow-1", run_id="run-1",
        workflow_type="SampleWorkflow", status=SimpleNamespace(name="RUNNING"),
        start_time=NOW, close_time=None)
    handle = SimpleNamespace(describe=AsyncMock(return_value=description))
    native = SimpleNamespace(namespace="sample", get_workflow_handle=lambda *args, **kwargs: handle)
    connector = AsyncMock(return_value=native)
    provider = ApprovedTemporalReadProvider(profile, secret_reader=reader, client_connector=connector)
    assert (await provider.describe(run()))["status"] == "running"
    options = connector.call_args.kwargs
    assert connector.call_args.args == ("temporal.internal:7233",)
    assert options["tls"].domain == "temporal.internal"
    assert options["tls"].client_private_key.endswith(b"key-AbCdEf")
    assert "private" not in run().model_dump_json()


def test_metric_window_is_scoped_bounded_and_does_not_invent_clipped_sample_counts():
    from aigp_console_api.temporal_contracts import TemporalMetricPoint
    app, service = setup()
    start, end = datetime.now(UTC) - timedelta(hours=1), datetime.now(UTC) - timedelta(seconds=1)
    value = TemporalMetricSeries(platform_application_ref=APP, environment=ENV,
        binding_ref="namespace:1", metric_key="backlog_count", source_schema_ref="metric-source:1",
        unit="count", labels={"application": APP, "environment": ENV, "namespace_binding": "namespace:1"},
        window_start=start, window_end=end, interval_seconds=60,
        points=(TemporalMetricPoint(timestamp=end - timedelta(minutes=20), value=5),
                TemporalMetricPoint(timestamp=end - timedelta(minutes=5), value=2)),
        sample_count=200, aggregation="gauge", observation=observation())
    service.register(value, "metric_series", "metric:1")
    response = TestClient(app).get("/v1/operations/temporal/metrics",
        params={"application_ref": APP, "environment": ENV, "binding_ref": "namespace:1",
                "metric_key": "backlog_count", "window": "15m"})
    assert response.status_code == 200
    result = response.json()[0]
    assert len(result["points"]) == 1
    assert result["points"][0]["value"] == 2
    assert result["sample_count"] is None
    assert result["coverage"] == "partial"
    response = TestClient(app).get("/v1/operations/temporal/metrics",
        params={"application_ref": APP, "environment": ENV, "binding_ref": "namespace:other",
                "metric_key": "backlog_count"})
    assert response.status_code == 404


def test_verified_poller_and_usable_worker_need_independent_identity_proof():
    from aigp_console_api.temporal_contracts import TemporalPollerView, TemporalWorkerView
    with pytest.raises(ValidationError):
        TemporalPollerView(poller_ref="poller:1", task_type="workflow", queue_binding_ref="queue:1",
            join_state="verified", observation=observation())
    yes = Observed(value=True, observation=observation())
    with pytest.raises(ValidationError):
        TemporalWorkerView(platform_application_ref=APP, environment=ENV, worker_version_ref="worker:1",
            namespace_binding_ref="namespace:1", compute_binding_ref="compute:1",
            intended=ReleaseIdentity(), observed=Observed(value=ReleaseIdentity(), observation=observation()),
            routing=Observed(value="current", observation=observation()),
            task_state=Observed(value="running", observation=observation()),
            self_ready=yes, self_draining=Observed(value=False, observation=observation()), usable=yes)


@pytest.mark.asyncio
async def test_server_and_namespace_observation_proves_only_its_source():
    pytest.importorskip("temporalio", reason="needs the optional temporal extra (uv sync --all-extras)")
    from types import SimpleNamespace
    from unittest.mock import AsyncMock

    from aigp_console_api.temporal_providers import (
        NativeTemporalReadAdapter,
        TemporalBindingMismatch,
    )
    native = SimpleNamespace(namespace="sample", workflow_service=SimpleNamespace(
        describe_namespace=AsyncMock(return_value=SimpleNamespace(namespace_info=SimpleNamespace(name="sample"))),
        get_system_info=AsyncMock(return_value=SimpleNamespace(server_version="1.29.1"))))
    provider = NativeTemporalReadAdapter(native, namespace_name="sample")
    assert await provider.service() == {"server_version": "1.29.1"}
    native.workflow_service.describe_namespace.return_value.namespace_info.name = "other"
    with pytest.raises(TemporalBindingMismatch):
        await provider.service()


@pytest.mark.asyncio
async def test_allocated_scope_keeps_security_domain_and_environment_boundaries():
    from dataclasses import replace

    from aigp_console_api.onboarding.service import (
        INDEX_SCOPE,
        OnboardingService,
        binding_key,
        header,
    )
    from aigp_console_api.onboarding_contracts import EnvironmentBinding, ScopeBindingIndex
    from aigp_console_api.onboarding_repository import MemoryOnboardingRepository, Write
    from aigp_console_api.temporal_services import service_from_environment
    repository = MemoryOnboardingRepository()
    scope = "onboarding-scope:sample-development"
    binding = EnvironmentBinding(**header("binding:sample", scope, "service:allocator"),
        application_ref=APP, environment=ENV, environment_policy_ref="policy:1",
        platform_baseline_ref="baseline:1", platform_baseline_version=1,
        platform_baseline_digest=DIGEST, application_baseline_ref="baseline:1",
        application_baseline_version=1, application_baseline_digest=DIGEST,
        source_policy_ref="source-policy:1", admission_ref="admission:1",
        security_domain_ref="security-domain:local")
    key = binding_key(APP, ENV)
    index = ScopeBindingIndex(**header(key, INDEX_SCOPE, "service:allocator"),
        application_ref=APP, environment=ENV, binding_scope_ref=scope, environment_binding_ref=binding.ref)
    repository.transaction((Write(scope, "binding", binding.ref, binding),
                            Write(INDEX_SCOPE, "binding-index", key, index)))
    lifecycle = OnboardingService(repository)
    service = service_from_environment(ConsoleState(), lifecycle)
    user = await DevelopmentPrincipalResolver()(actions="temporal:read", scopes=f"{scope},{ENV}")
    assert service.authorize(user, APP, ENV) == scope
    wrong_domain = replace(user, identity=user.identity.model_copy(update={"security_domain_id": "security-domain:other"}))
    with pytest.raises(HTTPException) as caught:
        service.authorize(wrong_domain, APP, ENV)
    assert caught.value.status_code == 403
    no_environment = replace(user, scope_refs=frozenset({scope}))
    with pytest.raises(HTTPException) as caught:
        service.authorize(no_environment, APP, ENV)
    assert caught.value.status_code == 403


def test_execution_namespace_cannot_join_another_service_binding():
    app, service = setup()
    row = run().model_copy(update={"service_binding_ref": "service:other"})
    service.register(TemporalServiceBinding(platform_application_ref=APP, environment=ENV,
        service_binding_ref="service:other", owner_ref="owner:platform", ownership="shared",
        provider_profile_ref="provider:temporal", connection_profile_ref="connection:other",
        revision=1, effective_snapshot_ref="snapshot:1", effective_snapshot_digest=DIGEST,
        namespace_binding_refs=("namespace:1",), capability_observation_ref="capability:other"),
        "service", "service:other")
    service.register(row.model_copy(update={"execution_binding_ref": "execution:other"}), "execution", "execution:other")
    response = TestClient(app).get("/v1/operations/temporal/executions/execution:other",
        params={"application_ref": APP, "environment": ENV})
    assert response.status_code == 409


@pytest.mark.asyncio
async def test_native_history_verifies_exact_type_before_reading_payload_events():
    pytest.importorskip("temporalio", reason="needs the optional temporal extra (uv sync --all-extras)")
    from types import SimpleNamespace
    from unittest.mock import AsyncMock

    from aigp_console_api.temporal_providers import (
        NativeTemporalReadAdapter,
        TemporalBindingMismatch,
    )
    description = SimpleNamespace(id=run().workflow_id, run_id="different-run",
        workflow_type=run().workflow_type, status=SimpleNamespace(name="RUNNING"),
        start_time=NOW, close_time=None)
    history = AsyncMock()
    native = SimpleNamespace(namespace="sample",
        get_workflow_handle=lambda *args, **kwargs: SimpleNamespace(describe=AsyncMock(return_value=description)),
        workflow_service=SimpleNamespace(get_workflow_execution_history=history))
    adapter = NativeTemporalReadAdapter(native, namespace_name="sample")
    with pytest.raises(TemporalBindingMismatch):
        await adapter.history(run(), token=None, limit=25)
    assert history.await_count == 0


def test_metadata_and_history_native_binding_mismatches_remain_conflicts():
    from types import SimpleNamespace
    from unittest.mock import AsyncMock

    from aigp_console_api.temporal_providers import TemporalBindingMismatch
    app, service = setup()
    service.providers["connection:1"] = SimpleNamespace(namespace_name="sample-namespace",
        metadata=AsyncMock(side_effect=TemporalBindingMismatch()),
        history=AsyncMock(side_effect=TemporalBindingMismatch()))
    client = TestClient(app)
    for endpoint in ("metadata", "history"):
        response = client.get(f"/v1/operations/temporal/executions/execution:1/{endpoint}",
            params={"application_ref": APP, "environment": ENV})
        assert response.status_code == 409


@pytest.mark.asyncio
async def test_observability_link_uses_allocated_authority_scope_and_environment():
    from dataclasses import replace
    from types import SimpleNamespace
    from unittest.mock import AsyncMock
    from urllib.parse import parse_qs, urlparse

    app, service = setup()
    scope = "onboarding-scope:sample-development"
    service.scope_resolver = lambda app, environment: scope
    service.inventory.insert(APP, ENV, "observability_join", "execution:1",
                             {"resource_ref": "resource:verified"})
    principal = await DevelopmentPrincipalResolver()(
        actions="temporal:execution:read,evidence:query", scopes=f"{scope},{ENV}")
    app.dependency_overrides[resolve_principal] = lambda: principal
    endpoint = "/v1/operations/temporal/executions/execution:1/links"
    response = TestClient(app).get(endpoint, params={"application_ref": APP, "environment": ENV})
    assert response.status_code == 200
    assert response.json()[0]["availability"] == "available"
    assert parse_qs(urlparse(response.json()[0]["url"]).query) == {
        "resource": ["resource:verified"], "application": [scope], "environment": [ENV],
        "execution": ["execution:1"],
    }
    # A console bookmark uses the disclosure scope. Native exact-run calls
    # remain bound to the canonical application/environment and registered run.
    describe = AsyncMock(return_value={"status": "running", "started_at": NOW, "closed_at": None})
    service.providers["connection:1"] = SimpleNamespace(
        namespace_name="sample-namespace", describe=describe)
    native_response = TestClient(app).get("/v1/operations/temporal/executions/execution:1",
        params={"application_ref": APP, "environment": ENV})
    assert native_response.status_code == 200
    native_row = describe.call_args.args[0]
    assert (native_row.platform_application_ref, native_row.environment, native_row.workflow_id,
            native_row.run_id) == (APP, ENV, "sample-workflow-1", "run-1")
    principal = replace(principal, action_scope_refs={
        "temporal:execution:read": frozenset({scope, ENV}),
        "evidence:query": frozenset({scope})})
    assert TestClient(app).get(endpoint, params={"application_ref": APP, "environment": ENV}).status_code == 403


@pytest.mark.asyncio
async def test_cached_service_projection_cannot_change_allocated_namespace_or_owner():
    app, service = setup()
    principal = await DevelopmentPrincipalResolver()()
    view = service.service_view(principal, APP, ENV, "service:1")
    projected = view.model_copy(update={
        "namespaces": (view.namespaces[0].model_copy(update={"namespace_name": "foreign"}),)})
    service.inventory.insert(APP, ENV, "service_view", "service:1", projected.model_dump(mode="json"))
    response = TestClient(app).get("/v1/operations/temporal/services/service:1",
        params={"application_ref": APP, "environment": ENV})
    assert response.status_code == 409


def test_execution_overview_cannot_bypass_metadata_authority_or_scoped_record_join():
    app, service = setup()
    endpoint = "/v1/operations/temporal/executions"
    params = {"application_ref": APP, "environment": ENV, "namespace_binding_ref": "namespace:1"}
    headers = {"x-aigp-actions": "temporal:execution:read"}
    client = TestClient(app)
    response = client.get(endpoint, params=params, headers=headers)
    assert response.status_code == 200
    assert response.json()["items"][0]["domain_state"]["value"] is None
    response = client.get(endpoint + "/execution:1",
        params={"application_ref": APP, "environment": ENV}, headers=headers)
    assert response.status_code == 200
    assert response.json()["domain_state"]["value"] is None
    foreign = run().model_copy(update={"platform_application_ref": "application:other",
                                      "execution_binding_ref": "execution:foreign"})
    service.inventory.insert(APP, ENV, "execution", "execution:foreign", foreign.model_dump(mode="json"))
    assert client.get(endpoint, params=params, headers=headers).status_code == 404


@pytest.mark.asyncio
async def test_routing_rechecks_native_capability_authority_and_uncertain_rpc():
    pytest.importorskip("temporalio", reason="needs the optional temporal extra (uv sync --all-extras)")
    from types import SimpleNamespace
    from unittest.mock import AsyncMock

    from aigp_console_api.temporal_providers import (
        NativeTemporalRoutingAdapter,
        TemporalSourceUnavailable,
    )
    command = SimpleNamespace(routing=SimpleNamespace(mode="current", build_id="approved-build"))
    write = AsyncMock()
    system = AsyncMock(return_value=SimpleNamespace(server_version="1.28.0"))
    native = SimpleNamespace(namespace="sample", workflow_service=SimpleNamespace(
        get_system_info=system, set_worker_deployment_current_version=write))
    journal = SimpleNamespace(dispatching=AsyncMock(), uncertain=AsyncMock())
    authority = AsyncMock()
    verifier = AsyncMock()
    adapter = NativeTemporalRoutingAdapter(native, namespace_name="sample",
        server_version="1.29.1", verify_targets=verifier, require_authority=authority,
        journal=journal)
    arguments = dict(effect_ref="effect:1", plan_digest=DIGEST,
        deployment_name="sample-worker", command=command, conflict_token=b"reviewed-token",
        expected_postcondition="routing:approved")
    with pytest.raises(TemporalSourceUnavailable):
        await adapter.apply(**arguments)
    assert write.await_count == 0
    assert journal.dispatching.await_count == 0
    system.return_value.server_version = "1.29.1"
    authority.side_effect = [None, PermissionError()]
    with pytest.raises(PermissionError):
        await adapter.apply(**arguments)
    assert write.await_count == 0
    authority.side_effect = None
    write.side_effect = TimeoutError()
    with pytest.raises(TemporalSourceUnavailable):
        await adapter.apply(**arguments)
    request = write.call_args.args[0]
    assert request.namespace == "sample"
    assert request.deployment_name == "sample-worker"
    assert request.build_id == "approved-build"
    assert request.conflict_token == b"reviewed-token"
    assert not request.allow_no_pollers and not request.ignore_missing_task_queues
    journal.uncertain.assert_awaited_once_with("effect:1", "ROUTING_RESPONSE_UNCONFIRMED")


def test_temporal_success_wire_schemas_are_closed_and_metadata_is_scoped():
    from types import SimpleNamespace
    from unittest.mock import AsyncMock

    app, service = setup()
    service.providers["connection:1"] = SimpleNamespace(namespace_name="sample-namespace",
        metadata=AsyncMock(return_value={"state": "waiting"}))
    endpoint = "/v1/operations/temporal/executions/execution:1/metadata"
    response = TestClient(app).get(endpoint, params={"application_ref": APP, "environment": ENV})
    assert response.status_code == 200
    assert response.json()["platform_application_ref"] == APP
    assert response.json()["environment"] == ENV
    assert response.json()["domain_state"]["value"] == "waiting"
    schema = app.openapi()
    routing = "/v1/operations/temporal/services/{service_binding_ref}/routing-plans"
    for path, method, status in [
        ("/v1/operations/temporal/executions/{execution_binding_ref}/metadata", "get", "200"),
        (routing, "post", "201"),
    ]:
        assert "$ref" in schema["paths"][path][method]["responses"][status]["content"]["application/json"]["schema"]
    assert schema["components"]["schemas"]["TemporalMetadataView"]["additionalProperties"] is False


def test_routing_planner_cannot_return_arbitrary_provider_payload():
    app, service = setup()
    service.plan_preparer = lambda **kwargs: {"provider_response": "not-a-reviewed-plan"}
    response = TestClient(app).post(
        "/v1/operations/temporal/services/service:1/routing-plans",
        params={"application_ref": APP, "environment": ENV},
        headers={"Idempotency-Key": "closed-planner-response"},
        json={"schema_version": "aigp.onboarding.v1", "subject_ref": "service:1",
            "expected_revision": 1, "payload": {"namespace_binding_ref": "namespace:1",
                "worker_deployment_ref": "worker:1", "candidate_ref": "candidate:1",
                "routing": {"mode": "current", "build_id": "approved-build"},
                "reason_code": "CANARY_CERTIFIED_RELEASE"}})
    assert response.status_code == 503
    assert response.json()["detail"]["code"] == "ROUTING_PLAN_UNVERIFIED"
