"""Temporal provider adapters with bounded exact-run reads and redaction.

Clients are supplied by trusted host factories after connection-profile
resolution. No browser-supplied address, native namespace or query is accepted.
"""
from __future__ import annotations

import asyncio
import hashlib
import re
from datetime import UTC, datetime, timedelta

from aigp_console_api.temporal_contracts import (
    Availability,
    Observation,
    Observed,
    TemporalHistoryEvent,
    TemporalPollerView,
    TemporalQueueView,
)


class TemporalSourceUnavailable(RuntimeError):
    pass


class TemporalBindingMismatch(RuntimeError):
    pass


class NativeTemporalReadAdapter:
    def __init__(self, client, *, namespace_name: str, timeout_seconds: float = 5, allowed_workflow_types: frozenset[str] = frozenset(), metadata_query_name: str | None = None, metadata_state_field: str | None = None, metadata_state_codes: frozenset[str] = frozenset()):
        if client.namespace != namespace_name:
            raise ValueError("client namespace does not match approved binding")
        self.client = client
        self.namespace_name = namespace_name
        self.timeout = timeout_seconds
        self.workflow_types = allowed_workflow_types
        self.metadata_query_name = metadata_query_name
        self.metadata_state_field = metadata_state_field
        self.metadata_state_codes = metadata_state_codes

    async def service(self):
        from temporalio.api.workflowservice.v1 import DescribeNamespaceRequest, GetSystemInfoRequest
        try:
            namespace = await asyncio.wait_for(self.client.workflow_service.describe_namespace(DescribeNamespaceRequest(namespace=self.namespace_name)), timeout=self.timeout)
            system = await asyncio.wait_for(self.client.workflow_service.get_system_info(GetSystemInfoRequest()), timeout=self.timeout)
        except Exception as error:
            raise TemporalSourceUnavailable("SERVICE_OBSERVATION_UNAVAILABLE") from error
        if namespace.namespace_info.name != self.namespace_name:
            raise TemporalBindingMismatch("NATIVE_NAMESPACE_BINDING_MISMATCH")
        if not system.server_version:
            raise TemporalSourceUnavailable("SERVER_VERSION_NOT_RECORDED")
        return {"server_version": system.server_version}

    def _handle(self, execution):
        if not execution.run_id:
            raise ValueError("exact registered run ID required")
        if self.workflow_types and execution.workflow_type not in self.workflow_types:
            raise ValueError("workflow type is not approved")
        return self.client.get_workflow_handle(execution.workflow_id, run_id=execution.run_id)

    async def describe(self, execution):
        try:
            result = await asyncio.wait_for(self._handle(execution).describe(), timeout=self.timeout)
        except Exception as error:
            raise TemporalSourceUnavailable("EXACT_RUN_DESCRIBE_UNAVAILABLE") from error
        if result.id != execution.workflow_id or result.run_id != execution.run_id or result.workflow_type != execution.workflow_type:
            raise TemporalBindingMismatch("NATIVE_EXECUTION_BINDING_MISMATCH")
        mapping = {"RUNNING": "running", "COMPLETED": "completed", "FAILED": "failed", "CANCELED": "cancelled", "TERMINATED": "terminated", "CONTINUED_AS_NEW": "continued_as_new", "TIMED_OUT": "timed_out"}
        if result.status.name not in mapping:
            raise TemporalSourceUnavailable("NATIVE_EXECUTION_STATUS_UNSUPPORTED")
        return {"status": mapping[result.status.name], "started_at": result.start_time, "closed_at": result.close_time}

    async def metadata(self, execution):
        if not self.metadata_query_name or not self.metadata_state_field or not self.metadata_state_codes:
            raise TemporalSourceUnavailable("METADATA_QUERY_PROFILE_NOT_CONNECTED")
        await self.describe(execution)
        try:
            value = await asyncio.wait_for(self._handle(execution).query(self.metadata_query_name), timeout=self.timeout)
        except Exception as error:
            raise TemporalSourceUnavailable("WORKER_QUERY_UNAVAILABLE") from error
        state = value.get(self.metadata_state_field) if isinstance(value, dict) else None
        if not isinstance(state, str) or state not in self.metadata_state_codes:
            raise TemporalSourceUnavailable("METADATA_PROJECTION_NOT_VERIFIED")
        # No arbitrary Query result reaches browser or helper.
        return {"state": state}

    async def history(self, execution, *, token: bytes | None, limit: int):
        from temporalio.api.common.v1 import WorkflowExecution
        from temporalio.api.enums.v1 import EventType
        from temporalio.api.workflowservice.v1 import GetWorkflowExecutionHistoryRequest
        # Confirm the native type/ID/run, not just the record's self-declared
        # workflow label, before history for an externally supplied binding.
        await self.describe(execution)
        try:
            result = await asyncio.wait_for(self.client.workflow_service.get_workflow_execution_history(GetWorkflowExecutionHistoryRequest(namespace=self.namespace_name, execution=WorkflowExecution(workflow_id=execution.workflow_id, run_id=execution.run_id), maximum_page_size=limit, next_page_token=token or b"", wait_new_event=False)), timeout=self.timeout)
        except Exception as error:
            raise TemporalSourceUnavailable("HISTORY_UNAVAILABLE") from error
        rows = []
        if len(result.history.events) > limit or len(result.next_page_token) > 8192:
            raise TemporalSourceUnavailable("HISTORY_PAGE_BOUND_EXCEEDED")
        for event in result.history.events:
            # Never serialize payloads, failures, headers, messages, rationales,
            # Search Attributes or arbitrary native detail attributes.
            try:
                if not event.HasField("event_time"):
                    raise ValueError("native event time is absent")
                rows.append(TemporalHistoryEvent(execution_binding_ref=execution.execution_binding_ref, event_id=event.event_id, event_type=EventType.Name(event.event_type), event_time=event.event_time.ToDatetime(tzinfo=UTC)))
            except ValueError as error:
                raise TemporalSourceUnavailable("NATIVE_HISTORY_SCHEMA_UNSUPPORTED") from error
        ids = [row.event_id for row in rows]
        if ids != sorted(set(ids)):
            raise TemporalSourceUnavailable("NATIVE_HISTORY_ORDER_UNVERIFIED")
        now = datetime.now(UTC)
        return rows, result.next_page_token or None, Observation(source_ref="temporal:native-history", observed_at=now, expires_at=now + timedelta(seconds=60), availability=Availability.AVAILABLE)

    async def queue(self, binding, task_type, *, isolated=False):
        """Native enhanced Describe with truthful, allocation-local projections.

        A shared queue's aggregate statistics can disclose another application's
        load. Without independent exclusivity verification, no native aggregate
        or poller information is exposed.
        """
        from temporalio.api.enums.v1 import DescribeTaskQueueMode, TaskQueueType
        from temporalio.api.taskqueue.v1 import TaskQueue, TaskQueueVersionSelection
        from temporalio.api.workflowservice.v1 import DescribeTaskQueueRequest

        from aigp_console_api.temporal_services import unavailable
        missing = Observed(observation=unavailable(binding.queue_binding_ref, "QUEUE_OWNERSHIP_COVERAGE_UNVERIFIED", Availability.UNAVAILABLE))
        base = dict(platform_application_ref=binding.platform_application_ref, environment=binding.environment, queue_binding_ref=binding.queue_binding_ref, namespace_binding_ref=binding.namespace_binding_ref, queue_name=binding.queue_name, task_type=task_type)
        if not isolated and binding.aggregate_scope != "application_exclusive":
            return TemporalQueueView(**base, backlog_count=missing, oldest_age_seconds=missing, arrival_per_second=missing, dispatch_per_second=missing, growth_per_second=missing, coverage="unavailable", exclusion_reason_codes=("QUEUE_OWNERSHIP_COVERAGE_UNVERIFIED",))
        kind = TaskQueueType.TASK_QUEUE_TYPE_WORKFLOW if task_type == "workflow" else TaskQueueType.TASK_QUEUE_TYPE_ACTIVITY
        request = DescribeTaskQueueRequest(namespace=self.namespace_name, task_queue=TaskQueue(name=binding.queue_name), task_queue_type=kind, api_mode=DescribeTaskQueueMode.DESCRIBE_TASK_QUEUE_MODE_ENHANCED, versions=TaskQueueVersionSelection(all_active=True, unversioned=True), report_stats=True, report_pollers=True, task_queue_types=[kind])
        try:
            response = await asyncio.wait_for(self.client.workflow_service.describe_task_queue(request), timeout=self.timeout)
        except Exception as error:
            raise TemporalSourceUnavailable("ENHANCED_QUEUE_DESCRIBE_UNAVAILABLE") from error
        now = datetime.now(UTC)
        observation = Observation(source_ref=binding.queue_binding_ref, observed_at=now, expires_at=now + timedelta(seconds=60), availability=Availability.AVAILABLE)
        def observed(value):
            return Observed(value=value, observation=observation)
        # Enhanced queues expose per-version statistics. Aggregate only an exact
        # authorized queue, never invent zero when the provider omitted stats.
        types = [version.types_info[kind] for version in response.versions_info.values() if kind in version.types_info]
        stats = [item.stats for item in types if item.HasField("stats")]
        if not stats:
            return TemporalQueueView(**base, backlog_count=missing, oldest_age_seconds=missing, arrival_per_second=missing, dispatch_per_second=missing, growth_per_second=missing, coverage="unavailable", exclusion_reason_codes=("ENHANCED_STATS_NOT_REPORTED",))
        raw_pollers = [poller for item in types for poller in item.pollers]
        pollers = {}
        for poller in raw_pollers:
            # Identity can contain a hostname or application data; never expose
            # it, nor interpret it as independent compute/release evidence.
            ref = "poller:" + hashlib.sha256(f"{binding.queue_binding_ref}\0{task_type}\0{poller.identity}".encode()).hexdigest()
            pollers[ref] = TemporalPollerView(poller_ref=ref, task_type=task_type, queue_binding_ref=binding.queue_binding_ref, last_access_at=poller.last_access_time.ToDatetime(tzinfo=UTC) if poller.HasField("last_access_time") else None, join_state="unjoined", observation=observation)
        arrival = sum(item.tasks_add_rate for item in stats)
        dispatch = sum(item.tasks_dispatch_rate for item in stats)
        return TemporalQueueView(**base, backlog_count=observed(sum(item.approximate_backlog_count for item in stats)), oldest_age_seconds=observed(max(item.approximate_backlog_age.ToTimedelta().total_seconds() for item in stats)), arrival_per_second=observed(arrival), dispatch_per_second=observed(dispatch), growth_per_second=observed(arrival - dispatch), pollers=tuple(pollers.values())[:100], coverage="partial", exclusion_reason_codes=("APPROXIMATE_NATIVE_STATS", "POLLER_COMPUTE_JOIN_UNVERIFIED"))


class NativeTemporalRoutingAdapter:
    """Only a trusted operation executor may call this mutating adapter.

    A prepared routing payload binds an independent poller/compute verifier,
    native conflict token and candidate; callback success alone is insufficient.
    """
    def __init__(self, client, *, namespace_name, server_version, verify_targets, require_authority, journal, timeout_seconds=5):
        parts = tuple(int(x) for x in server_version.split(".")[:3])
        if parts < (1, 29, 1):
            raise ValueError("worker-deployment routing requires server >=1.29.1")
        if client.namespace != namespace_name:
            raise ValueError("routing client namespace mismatch")
        self.client = client
        self.verify_targets = verify_targets
        self.require_authority = require_authority
        self.journal = journal
        self.namespace = namespace_name
        self.timeout = timeout_seconds

    async def apply(self, *, effect_ref, plan_digest, deployment_name, command, conflict_token, expected_postcondition):
        from temporalio.api.workflowservice.v1 import (
            GetSystemInfoRequest,
            SetWorkerDeploymentCurrentVersionRequest,
            SetWorkerDeploymentRampingVersionRequest,
        )
        if not conflict_token or not command.routing.build_id:
            raise ValueError("reviewed routing conflict token/build identity required")
        try:
            system = await asyncio.wait_for(self.client.workflow_service.get_system_info(GetSystemInfoRequest()), timeout=self.timeout)
        except Exception as error:
            raise TemporalSourceUnavailable("ROUTING_CAPABILITY_UNAVAILABLE") from error
        version = re.match(r"^([0-9]+)\.([0-9]+)\.([0-9]+)(?:$|[-+])", system.server_version)
        if version is None or tuple(map(int, version.groups())) < (1, 29, 1):
            raise TemporalSourceUnavailable("WORKER_DEPLOYMENT_ROUTING_UNSUPPORTED")
        await self.verify_targets(command)
        await self.require_authority(effect_ref, plan_digest)
        await self.journal.dispatching(effect_ref)
        # Journaling can wait on a durable provider. Recheck current authority
        # after that wait and immediately before the native write.
        await self.require_authority(effect_ref, plan_digest)
        params = {"namespace": self.namespace, "deployment_name": deployment_name, "build_id": command.routing.build_id, "conflict_token": conflict_token, "identity": "aigp-reviewed-routing", "ignore_missing_task_queues": False, "allow_no_pollers": False}
        try:
            if command.routing.mode == "current":
                await asyncio.wait_for(self.client.workflow_service.set_worker_deployment_current_version(SetWorkerDeploymentCurrentVersionRequest(**params)), timeout=self.timeout)
            else:
                await asyncio.wait_for(self.client.workflow_service.set_worker_deployment_ramping_version(SetWorkerDeploymentRampingVersionRequest(**params, percentage=command.routing.percentage)), timeout=self.timeout)
        except Exception as error:
            await self.journal.uncertain(effect_ref, "ROUTING_RESPONSE_UNCONFIRMED")
            raise TemporalSourceUnavailable("ROUTING_RECONCILIATION_REQUIRED") from error
        # Verifier independently observes provider routing plus exact compute.
        return await self.verify_targets(command, expected_postcondition=expected_postcondition)
