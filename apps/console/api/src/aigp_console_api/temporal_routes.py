"""Allowlisted operations routes; binding ownership precedes every provider call."""
from __future__ import annotations

import asyncio
import base64
from datetime import UTC, datetime, timedelta
from typing import Annotated, Literal
from urllib.parse import urlencode

from fastapi import Depends, Header, HTTPException, Query
from pydantic import ValidationError

from aigp_console_api.auth import ConsolePrincipal, resolve_principal
from aigp_console_api.onboarding_contracts import PlanProjection
from aigp_console_api.temporal_contracts import (
    Availability,
    MetricKey,
    Observed,
    Ref,
    RoutingPlanCommand,
    TemporalHistoryPage,
    TemporalHumanWorkView,
    TemporalLinkView,
    TemporalMetadataView,
    TemporalMetricSeries,
    TemporalNamespaceView,
    TemporalQueueBinding,
    TemporalQueueView,
    TemporalServiceBinding,
    TemporalServiceView,
    TemporalWorkerView,
    TemporalWorkflowPage,
    TemporalWorkflowView,
)
from aigp_console_api.temporal_providers import TemporalBindingMismatch, TemporalSourceUnavailable
from aigp_console_api.temporal_services import (
    current_projection,
    observed,
    service_from_environment,
    unavailable,
)

Principal = Annotated[ConsolePrincipal, Depends(resolve_principal)]
Application = Annotated[Ref, Query()]
Environment = Annotated[Ref, Query()]
Limit = Annotated[int, Query(ge=1, le=100)]
NATIVE_READ_BUDGET_SECONDS = 18.0
MAX_NATIVE_READ_CONCURRENCY = 8


def _discard_native_result(task):
    """Consume a late exception without returning native details to a caller."""
    if not task.cancelled():
        task.exception()


async def _native_read(operation, *, deadline=None):
    """Bound the whole read, including credentials, connection and all RPCs."""
    loop = asyncio.get_running_loop()
    remaining = ((deadline if deadline is not None else
                  loop.time() + NATIVE_READ_BUDGET_SECONDS) - loop.time())
    if remaining <= 0:
        raise TemporalSourceUnavailable("NATIVE_READ_DEADLINE")
    task = asyncio.create_task(operation())
    try:
        done, _ = await asyncio.wait((task,), timeout=remaining)
        if not done:
            raise TemporalSourceUnavailable("NATIVE_READ_DEADLINE")
        try:
            return task.result()
        except (TemporalSourceUnavailable, TemporalBindingMismatch, HTTPException):
            raise
        except Exception:
            raise TemporalSourceUnavailable("NATIVE_READ_UNAVAILABLE") from None
    finally:
        if not task.done():
            # Do not await cancellation past the response deadline. Native
            # transports have their own bounds; the task owns its native client.
            task.cancel()
            task.add_done_callback(_discard_native_result)


async def _native_views(operations):
    """One shared deadline and bounded fanout for an entire response."""
    deadline = asyncio.get_running_loop().time() + NATIVE_READ_BUDGET_SECONDS
    semaphore = asyncio.Semaphore(MAX_NATIVE_READ_CONCURRENCY)

    async def read(operation, fallback):
        async with semaphore:
            try:
                return await _native_read(operation, deadline=deadline)
            except TemporalSourceUnavailable:
                return fallback
            except TemporalBindingMismatch:
                raise HTTPException(409, {"code": "BINDING_MISMATCH", "message": "Native observation differs from its registered allocation"}) from None

    tasks = [asyncio.create_task(read(operation, fallback))
             for operation, fallback in operations]
    try:
        return await asyncio.gather(*tasks)
    finally:
        for task in tasks:
            if not task.done():
                task.cancel()
                task.add_done_callback(_discard_native_result)


def register_temporal_routes(app, state):
    if not getattr(app.state, "temporal_service", None):
        app.state.temporal_service = service_from_environment(state, getattr(app.state, "onboarding_service", None))
        from aigp_console_api.temporal_connections import configure_temporal_service
        configure_temporal_service(app.state.temporal_service)
    service = app.state.temporal_service
    prefix = "/v1/operations/temporal"

    def public_execution(principal, application_ref, environment, row):
        updates = {"domain_case": None, "human_work": None}
        try:
            service.authorize(principal, application_ref, environment, "temporal:metadata:query")
        except HTTPException as error:
            if error.status_code != 403:
                raise
            updates["domain_state"] = Observed(observation=unavailable(
                row.execution_binding_ref, "METADATA_QUERY_AUTHORITY_REQUIRED"))
        return row.model_copy(update=updates)

    def provider_for(principal, application_ref, environment, execution):
        binding = service.record(principal, application_ref, environment, "service", execution.service_binding_ref, TemporalServiceBinding, "temporal:execution:read")
        provider = service.provider(binding)
        if provider is None:
            raise HTTPException(503, {"code": "SOURCE_UNAVAILABLE", "message": "Approved Temporal connection is not configured"})
        namespace = service.namespace(principal, application_ref, environment, execution.namespace_binding_ref, "temporal:execution:read")
        if provider.namespace_name != namespace.namespace_name:
            raise HTTPException(409, {"code": "BINDING_MISMATCH", "message": "Provider connection differs from namespace allocation"})
        return provider

    def service_preflight(principal, application_ref, environment, ref):
        value = service.service_view(principal, application_ref, environment, ref)
        binding = service.record(principal, application_ref, environment, "service", ref, TemporalServiceBinding)
        provider = service.provider(binding)
        if provider is not None and hasattr(provider, "service"):
            if sum(item.namespace_name == provider.namespace_name
                   for item in value.namespaces) != 1:
                raise HTTPException(409, {"code": "BINDING_MISMATCH", "message": "Provider namespace differs from the approved service allocation"})
        missing = unavailable(ref, "NATIVE_READ_UNAVAILABLE", Availability.UNAVAILABLE)
        fallback = value.model_copy(update={
            "connection": Observed(observation=missing),
            "observed_versions": Observed(observation=missing),
            "namespaces": tuple(item.model_copy(update={"observation": missing})
                                for item in value.namespaces),
        })
        return fallback

    def queue_preflight(principal, application_ref, environment, binding):
        namespace = service.namespace(principal, application_ref, environment, binding.namespace_binding_ref)
        if namespace.service_binding_ref != binding.service_binding_ref:
            raise HTTPException(409, {"code": "BINDING_MISMATCH", "message": "Queue service differs from namespace allocation"})
        owner = service.record(principal, application_ref, environment, "service", binding.service_binding_ref, TemporalServiceBinding)
        provider = service.provider(owner)
        if provider is not None and provider.namespace_name != namespace.namespace_name:
            raise HTTPException(409, {"code": "BINDING_MISMATCH", "message": "Provider namespace differs from allocation"})
        return provider is not None

    def queue_reads(principal, application_ref, environment, bindings):
        operations = []
        for binding in bindings:
            configured = queue_preflight(principal, application_ref, environment, binding)
            for kind in binding.task_types:
                fallback = service.queue_unavailable(binding, kind)
                if configured:
                    missing = Observed(observation=unavailable(
                        binding.queue_binding_ref, "NATIVE_READ_UNAVAILABLE", Availability.UNAVAILABLE))
                    fallback = fallback.model_copy(update={
                        field: missing for field in ("backlog_count", "oldest_age_seconds",
                            "arrival_per_second", "dispatch_per_second", "growth_per_second")
                    })

                async def read(binding=binding, kind=kind, fallback=fallback, configured=configured):
                    value = await service.queue_view(
                        principal, application_ref, environment, binding, kind)
                    return fallback if configured and value.coverage == "unavailable" else value

                operations.append((read, fallback))
        return operations

    @app.get(prefix + "/services", response_model=list[TemporalServiceView])
    async def services(principal: Principal, application_ref: Application, environment: Environment):
        service.authorize(principal, application_ref, environment)
        rows, _ = service.inventory.list(application_ref, environment, "service", limit=64)
        operations = []
        for row in rows:
            ref = row["service_binding_ref"]
            fallback = service_preflight(principal, application_ref, environment, ref)
            operations.append((
                lambda ref=ref: service.observed_service_view(principal, application_ref, environment, ref),
                fallback,
            ))
        return await _native_views(operations)

    @app.get(prefix + "/services/{service_binding_ref}", response_model=TemporalServiceView)
    async def service_detail(service_binding_ref: Ref, principal: Principal, application_ref: Application, environment: Environment):
        fallback = service_preflight(principal, application_ref, environment, service_binding_ref)
        return (await _native_views([(
            lambda: service.observed_service_view(principal, application_ref, environment, service_binding_ref),
            fallback,
        )]))[0]

    @app.get(prefix + "/namespaces/{namespace_binding_ref}", response_model=TemporalNamespaceView)
    def namespace_detail(namespace_binding_ref: Ref, principal: Principal, application_ref: Application, environment: Environment):
        row = service.namespace(principal, application_ref, environment, namespace_binding_ref)
        return TemporalNamespaceView(**row.model_dump(exclude={"schema_id", "authorization_profile_ref", "starter_identity_ref", "worker_identity_refs", "retention_policy_ref", "codec_policy_ref", "revision", "verification_refs"}), observation=unavailable(row.namespace_binding_ref))

    @app.get(prefix + "/namespaces/{namespace_binding_ref}/queues", response_model=list[TemporalQueueView])
    async def queues(namespace_binding_ref: Ref, principal: Principal, application_ref: Application, environment: Environment):
        ns = service.namespace(principal, application_ref, environment, namespace_binding_ref)
        bindings = []
        for ref in ns.queue_binding_refs:
            binding = service.record(principal, application_ref, environment, "queue", ref, TemporalQueueBinding)
            if binding.namespace_binding_ref != ns.namespace_binding_ref:
                raise HTTPException(409, {"code": "BINDING_MISMATCH", "message": "Queue is not allocated to namespace"})
            bindings.append(binding)
        return await _native_views(queue_reads(principal, application_ref, environment, bindings))

    @app.get(prefix + "/queues/{queue_binding_ref}", response_model=list[TemporalQueueView])
    async def queue(queue_binding_ref: Ref, principal: Principal, application_ref: Application, environment: Environment):
        binding = service.record(principal, application_ref, environment, "queue", queue_binding_ref, TemporalQueueBinding)
        return await _native_views(queue_reads(principal, application_ref, environment, [binding]))

    @app.get(prefix + "/workers", response_model=list[TemporalWorkerView])
    def workers(principal: Principal, application_ref: Application, environment: Environment, namespace_binding_ref: Ref):
        service.namespace(principal, application_ref, environment, namespace_binding_ref)
        rows, _ = service.inventory.list(application_ref, environment, "worker_view", limit=100)
        return [service.record(principal, application_ref, environment, "worker_view",
                               x["worker_version_ref"], TemporalWorkerView)
                for x in rows if x["namespace_binding_ref"] == namespace_binding_ref]

    @app.get(prefix + "/executions", response_model=TemporalWorkflowPage)
    def executions(principal: Principal, application_ref: Application, environment: Environment, namespace_binding_ref: Ref, state: Literal["running", "completed", "failed", "cancelled", "terminated", "continued_as_new", "timed_out"] | None = None, cursor: str | None = None, limit: Limit = 25):
        service.namespace(principal, application_ref, environment, namespace_binding_ref, "temporal:execution:read")
        after = service.cursor_token(principal, application_ref, environment, cursor, "execution", namespace_binding_ref, limit, state)
        # Scope-local registered runs, never native Visibility by app label.
        rows, next_token = service.inventory.list(application_ref, environment, "execution", limit=limit, after=after)
        values = [service.execution(principal, application_ref, environment, x["execution_binding_ref"])
                  for x in rows if x["namespace_binding_ref"] == namespace_binding_ref and (state is None or x["native_status"]["value"] == state)]
        values = [public_execution(principal, application_ref, environment, value) for value in values]
        nxt = service.cursor(principal, application_ref, environment, "execution", namespace_binding_ref, limit, next_token, state) if next_token else None
        return TemporalWorkflowPage(platform_application_ref=application_ref, environment=environment, items=tuple(values), next_cursor=nxt, has_more=bool(nxt), observed_at=datetime.now(UTC), coverage="partial")

    @app.get(prefix + "/executions/{execution_binding_ref}", response_model=TemporalWorkflowView)
    async def execution(execution_binding_ref: Ref, principal: Principal, application_ref: Application, environment: Environment):
        row = service.execution(principal, application_ref, environment, execution_binding_ref)
        row = public_execution(principal, application_ref, environment, row)
        try:
            provider = provider_for(principal, application_ref, environment, row)
            result = await _native_read(lambda: provider.describe(row))
            return row.model_copy(update={"native_status": observed(result["status"], row.execution_binding_ref), "started_at": result["started_at"], "closed_at": result["closed_at"]})
        except HTTPException as error:
            if error.status_code != 503:
                raise
            return row.model_copy(update={"native_status": Observed(observation=unavailable(row.execution_binding_ref))})
        except TemporalSourceUnavailable:
            # A registered run receipt remains valid even while Describe is down.
            return row.model_copy(update={"native_status": Observed(observation=unavailable(
                row.execution_binding_ref, "NATIVE_READ_UNAVAILABLE", Availability.UNAVAILABLE))})
        except TemporalBindingMismatch:
            raise HTTPException(409, {"code": "BINDING_MISMATCH", "message": "Native execution differs from the registered run"}) from None

    @app.get(prefix + "/executions/{execution_binding_ref}/history", response_model=TemporalHistoryPage)
    async def history(execution_binding_ref: Ref, principal: Principal, application_ref: Application, environment: Environment, cursor: str | None = None, limit: Limit = 25):
        service.authorize(principal, application_ref, environment, "temporal:history:read")
        row = service.execution(principal, application_ref, environment, execution_binding_ref)
        token = service.cursor_token(principal, application_ref, environment, cursor, "history", execution_binding_ref, limit)
        provider = provider_for(principal, application_ref, environment, row)
        try:
            items, next_token, observation = await _native_read(
                lambda: provider.history(row, token=base64.b64decode(token) if token else None, limit=limit))
        except TemporalSourceUnavailable:
            raise HTTPException(503, {"code": "SOURCE_UNAVAILABLE", "message": "Redacted exact-run history is unavailable"}) from None
        except TemporalBindingMismatch:
            raise HTTPException(409, {"code": "BINDING_MISMATCH", "message": "Native execution differs from the registered run"}) from None
        nxt = service.cursor(principal, application_ref, environment, "history", execution_binding_ref, limit, base64.b64encode(next_token).decode()) if next_token else None
        return TemporalHistoryPage(platform_application_ref=application_ref, environment=environment, execution_binding_ref=execution_binding_ref, items=tuple(items), next_cursor=nxt, has_more=bool(nxt), high_water_event_id=max((x.event_id for x in items), default=0), coverage="partial" if nxt or cursor else "complete", observation=observation)

    @app.get(prefix + "/executions/{execution_binding_ref}/metadata", response_model=TemporalMetadataView)
    async def metadata(execution_binding_ref: Ref, principal: Principal, application_ref: Application, environment: Environment):
        service.authorize(principal, application_ref, environment, "temporal:metadata:query")
        row = service.execution(principal, application_ref, environment, execution_binding_ref)
        try:
            provider = provider_for(principal, application_ref, environment, row)
            result = await _native_read(lambda: provider.metadata(row))
        except TemporalSourceUnavailable:
            raise HTTPException(503, {"code": "WORKER_QUERY_UNAVAILABLE", "message": "Approved metadata Query is unavailable"}) from None
        except TemporalBindingMismatch:
            raise HTTPException(409, {"code": "BINDING_MISMATCH", "message": "Native execution differs from the registered run"}) from None
        return TemporalMetadataView(platform_application_ref=application_ref, environment=environment,
            execution_binding_ref=execution_binding_ref, domain_state=observed(result["state"], execution_binding_ref))

    @app.get(prefix + "/metrics", response_model=list[TemporalMetricSeries])
    def metrics(principal: Principal, application_ref: Application, environment: Environment, binding_ref: Ref, metric_key: MetricKey, window: Literal["15m", "1h", "24h"] = "15m"):
        subject = service.metric_binding(principal, application_ref, environment, binding_ref)
        rows, _ = service.inventory.list(application_ref, environment, "metric_series", limit=100)
        values = [TemporalMetricSeries.model_validate(x) for x in rows if x["binding_ref"] == binding_ref and x["metric_key"] == metric_key]
        if not values:
            raise HTTPException(503, {"code": "SOURCE_UNAVAILABLE", "message": "Approved metric mapping/source is not connected"})
        now = datetime.now(UTC)
        earliest = now - {"15m": timedelta(minutes=15), "1h": timedelta(hours=1), "24h": timedelta(days=1)}[window]
        result = []
        for value in values:
            if ((value.platform_application_ref, value.environment) != (application_ref, environment)
                    or value.labels.get("application") not in {None, application_ref}
                    or value.labels.get("environment") not in {None, environment}
                    or hasattr(subject, "namespace_binding_ref") and value.labels.get("namespace_binding") not in {None, subject.namespace_binding_ref}
                    or hasattr(subject, "queue_binding_ref") and value.labels.get("queue_binding") not in {None, subject.queue_binding_ref}):
                raise HTTPException(409, {"code": "BINDING_MISMATCH", "message": "Metric labels differ from the authorized allocation"})
            end = min(now, value.window_end)
            start = max(earliest, value.window_start)
            if start >= end:
                continue
            points = tuple(point for point in value.points if start <= point.timestamp <= end)
            clipped = (start, end) != (value.window_start, value.window_end)
            result.append(current_projection(value.model_copy(update={"window_start": start, "window_end": end, "points": points,
                "sample_count": None if clipped else value.sample_count, "coverage": "partial" if clipped else value.coverage}), now))
        if not result:
            raise HTTPException(503, {"code": "SOURCE_UNAVAILABLE", "message": "No approved metrics cover the selected time window"})
        return result

    @app.get(prefix + "/executions/{execution_binding_ref}/human-work", response_model=TemporalHumanWorkView)
    def human_work(execution_binding_ref: Ref, principal: Principal, application_ref: Application, environment: Environment):
        service.authorize(principal, application_ref, environment, "temporal:human-work:read")
        execution = service.execution(principal, application_ref, environment, execution_binding_ref)
        if service.domain_authorizer is None or not service.domain_authorizer(principal, execution):
            raise HTTPException(403, {"code": "DOMAIN_DISCLOSURE_DENIED", "message": "Business-review disclosure authority is required"})
        return service.record(principal, application_ref, environment, "human_work", execution_binding_ref, TemporalHumanWorkView, "temporal:human-work:read")

    @app.get(prefix + "/executions/{execution_binding_ref}/links", response_model=list[TemporalLinkView])
    def links(execution_binding_ref: Ref, principal: Principal, application_ref: Application, environment: Environment):
        row = service.execution(principal, application_ref, environment, execution_binding_ref)
        # Resource association is trusted registration, never synthesized native ID.
        stored = service.inventory.get(application_ref, environment, "observability_join", execution_binding_ref)
        missing = unavailable(execution_binding_ref)
        if stored and stored.get("resource_ref"):
            authority_scope = service.authorize(principal, application_ref, environment, "evidence:query")
            url = "/observability?" + urlencode({"resource": stored["resource_ref"], "application": authority_scope, "environment": environment, "execution": row.execution_binding_ref})
            console = TemporalLinkView(kind="observability", url=url, availability="available", resource_ref=stored["resource_ref"], execution_binding_ref=execution_binding_ref, observation=observed(True, execution_binding_ref).observation)
        else:
            console = TemporalLinkView(kind="observability", availability="not_connected", execution_binding_ref=execution_binding_ref, reason_code="NO_AUTHORIZED_RESOURCE_JOIN", observation=missing)
        # No native UI link without a configured equivalent disclosure adapter.
        native = TemporalLinkView(kind="native_temporal_ui", availability="unsupported", execution_binding_ref=execution_binding_ref, reason_code="NATIVE_UI_SCOPE_NOT_VERIFIED", observation=unavailable(execution_binding_ref, "NATIVE_UI_SCOPE_NOT_VERIFIED"))
        return [console, native]

    @app.post(prefix + "/services/{service_binding_ref}/routing-plans", response_model=PlanProjection, status_code=201)
    def routing(service_binding_ref: Ref, command: RoutingPlanCommand, principal: Principal, application_ref: Application, environment: Environment, idempotency_key: Annotated[str, Header(alias="Idempotency-Key", min_length=1, max_length=128)]):
        scope = service.authorize(principal, application_ref, environment, "temporal:routing:plan")
        if any(ord(c) < 32 or ord(c) > 126 for c in idempotency_key):
            raise HTTPException(422, {"code": "INVALID_COMMAND", "message": "Command key must be printable ASCII"})
        binding = service.record(principal, application_ref, environment, "service", service_binding_ref, TemporalServiceBinding, "temporal:routing:plan")
        if command.subject_ref != binding.service_binding_ref or command.expected_revision != binding.revision:
            raise HTTPException(409, {"code": "REVISION_CONFLICT", "message": "Reload the binding before planning routing"})
        namespace = service.namespace(principal, application_ref, environment, command.payload.namespace_binding_ref, "temporal:routing:plan")
        if namespace.service_binding_ref != binding.service_binding_ref:
            raise HTTPException(409, {"code": "BINDING_MISMATCH", "message": "Namespace belongs to another service"})
        if service.plan_preparer is None:
            raise HTTPException(503, {"code": "SOURCE_UNAVAILABLE", "message": "Reviewed routing provider planner is not configured"})
        try:
            projection = PlanProjection.model_validate(service.plan_preparer(
                principal=principal, binding=binding, namespace=namespace,
                command=command, idempotency_key=idempotency_key))
        except ValidationError:
            raise HTTPException(503, {"code": "ROUTING_PLAN_UNVERIFIED", "message": "Provider planner did not return a reviewed common plan"}) from None
        if (projection.plan.scope_ref != scope or projection.status.scope_ref != scope
                or projection.plan.purpose != "runtime_routing"
                or projection.status.plan_ref != projection.plan.ref
                or projection.status.plan_digest != projection.plan.plan_digest
                or projection.status_revision != projection.status.revision):
            raise HTTPException(409, {"code": "BINDING_MISMATCH", "message": "Routing plan differs from its authorized scope or status"})
        return projection
