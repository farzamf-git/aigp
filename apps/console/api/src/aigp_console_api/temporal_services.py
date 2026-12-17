"""Scoped Temporal inventory and disclosure services.

This inventory is populated by trusted allocation/run registration adapters, not
by a public request's namespace, endpoint, Search Attribute, or desired version.
"""
from __future__ import annotations

import hashlib
import json
import os
from collections.abc import Callable
from datetime import UTC, datetime, timedelta
from threading import RLock
from typing import Any, Protocol
from uuid import uuid4

from fastapi import HTTPException
from pydantic import BaseModel

from aigp_console_api.auth import ConsolePrincipal
from aigp_console_api.temporal_contracts import (
    Availability,
    Observation,
    Observed,
    TemporalNamespaceBinding,
    TemporalNamespaceView,
    TemporalQueueBinding,
    TemporalQueueView,
    TemporalServiceBinding,
    TemporalServiceView,
    TemporalVersions,
    TemporalWorkerView,
    TemporalWorkflowView,
)


class TemporalInventory(Protocol):
    def get(self, app: str, environment: str, kind: str, ref: str) -> dict | None: ...
    def list(self, app: str, environment: str, kind: str, *, limit: int, after: str | None = None) -> tuple[list[dict], str | None]: ...
    def insert(self, app: str, environment: str, kind: str, ref: str, document: dict) -> None: ...


def _partition(app, environment, kind):
    digest = hashlib.sha256(json.dumps([app, environment], separators=(",", ":")).encode()).hexdigest()
    return f"TEMPORAL#{digest}#{kind}"


class MemoryTemporalInventory:
    def __init__(self):
        self._records: dict[tuple[str, str], str] = {}
        self._lock = RLock()

    def get(self, app, environment, kind, ref):
        with self._lock:
            value = self._records.get((_partition(app, environment, kind), ref))
            return json.loads(value) if value is not None else None

    def list(self, app, environment, kind, *, limit, after=None):
        with self._lock:
            pk = _partition(app, environment, kind)
            keys = sorted(key for part, key in self._records if part == pk and (after is None or key > after))
            selected = keys[:limit]
            return ([json.loads(self._records[(pk, key)]) for key in selected], selected[-1] if len(keys) > limit else None)

    def insert(self, app, environment, kind, ref, document):
        value = json.dumps(document, sort_keys=True, separators=(",", ":"), allow_nan=False)
        key = (_partition(app, environment, kind), ref)
        with self._lock:
            old = self._records.get(key)
            if old is not None and old != value:
                raise HTTPException(409, {"code": "IMMUTABLE_BINDING_CONFLICT", "message": "Registered content already differs"})
            self._records[key] = value


class DynamoTemporalInventory:
    """Scoped additive partitions in the hosted Console table; never Scan."""
    def __init__(self, table):
        self.table = table

    def get(self, app, environment, kind, ref):
        item = self.table.get_item(Key={"pk": _partition(app, environment, kind), "sk": ref}, ConsistentRead=True).get("Item")
        return json.loads(item["document"]) if item else None

    def list(self, app, environment, kind, *, limit, after=None):
        from boto3.dynamodb.conditions import Key
        query = {"KeyConditionExpression": Key("pk").eq(_partition(app, environment, kind)), "Limit": limit, "ConsistentRead": True}
        if after:
            query["ExclusiveStartKey"] = {"pk": _partition(app, environment, kind), "sk": after}
        result = self.table.query(**query)
        return ([json.loads(x["document"]) for x in result.get("Items", [])], result.get("LastEvaluatedKey", {}).get("sk"))

    def insert(self, app, environment, kind, ref, document):
        from botocore.exceptions import ClientError
        text = json.dumps(document, sort_keys=True, separators=(",", ":"), allow_nan=False)
        try:
            self.table.put_item(Item={"pk": _partition(app, environment, kind), "sk": ref, "document": text}, ConditionExpression="attribute_not_exists(pk)")
        except ClientError as error:
            if error.response["Error"]["Code"] != "ConditionalCheckFailedException":
                raise
            if self.get(app, environment, kind, ref) != document:
                raise HTTPException(409, {"code": "IMMUTABLE_BINDING_CONFLICT", "message": "Registered content already differs"}) from None


def unavailable(source="temporal:unconnected", reason="SOURCE_NOT_CONNECTED", availability=Availability.NOT_CONNECTED):
    return Observation(source_ref=source, availability=availability, reason_code=reason)


def observed(value, source, ttl=60):
    now = datetime.now(UTC)
    return Observed(value=value, observation=Observation(source_ref=source, observed_at=now, expires_at=now + timedelta(seconds=ttl), availability=Availability.AVAILABLE))


def current_projection(value, now=None):
    """Expire stored observations recursively without losing recorded values."""
    now = now or datetime.now(UTC)
    if isinstance(value, Observation):
        return value.current(now)
    if isinstance(value, BaseModel):
        result = value.model_copy(update={name: current_projection(getattr(value, name), now) for name in type(value).model_fields})
        if isinstance(result, TemporalWorkerView) and result.usable.value is True:
            dependencies = (result.observed, result.task_state, result.self_ready, result.self_draining)
            if any(item.observation.availability is not Availability.AVAILABLE for item in dependencies):
                expiry = result.usable.observation.model_copy(update={"availability": Availability.STALE, "reason_code": "WORKER_DEPENDENCY_OBSERVATION_EXPIRED"})
                result = result.model_copy(update={"usable": result.usable.model_copy(update={"observation": expiry})})
        return result
    if isinstance(value, tuple):
        return tuple(current_projection(item, now) for item in value)
    if isinstance(value, list):
        return [current_projection(item, now) for item in value]
    if isinstance(value, dict):
        return {name: current_projection(item, now) for name, item in value.items()}
    return value


class TemporalOperationsService:
    def __init__(self, inventory: TemporalInventory, scope_resolver: Callable[[str, str], str], *, providers: dict[str, Any] | None = None, domain_authorizer: Callable | None = None, plan_preparer: Callable | None = None, authorized_scope_resolver: Callable | None = None):
        self.inventory = inventory
        self.scope_resolver = scope_resolver
        self.providers = providers or {}
        self.domain_authorizer = domain_authorizer
        self.plan_preparer = plan_preparer
        self.authorized_scope_resolver = authorized_scope_resolver

    def authorize(self, principal, app, environment, action=None):
        if action:
            scope = (self.authorized_scope_resolver(app, environment, principal, action)
                     if self.authorized_scope_resolver else self.scope_resolver(app, environment))
            principal.require(action, scope)
            principal.require(action, environment)
        else:
            choices = [x for x in ("temporal:read", "fleet:read", "execute:read") if x in principal.actions or "*" in principal.actions]
            if not choices:
                principal.require("temporal:read")
            allowed = False
            for choice in choices:
                try:
                    scope = (self.authorized_scope_resolver(app, environment, principal, choice)
                             if self.authorized_scope_resolver else self.scope_resolver(app, environment))
                    principal.require(choice, scope)
                    principal.require(choice, environment)
                    allowed = True
                    break
                except HTTPException as error:
                    if error.status_code != 403:
                        raise
                    continue
            if not allowed:
                raise HTTPException(403, {"code": "ACTION_DENIED", "message": "Temporal scope is not permitted"})
        return scope

    def record(self, principal, app, environment, kind, ref, model, action=None):
        self.authorize(principal, app, environment, action)
        document = self.inventory.get(app, environment, kind, ref)
        if document is None:
            raise HTTPException(404, {"code": "BINDING_NOT_FOUND", "message": "Temporal binding is not available in this scope"})
        value = model.model_validate(document)
        if (value.platform_application_ref, value.environment) != (app, environment):
            raise HTTPException(404, {"code": "BINDING_NOT_FOUND", "message": "Temporal binding is not available in this scope"})
        return current_projection(value)

    def register(self, record: BaseModel, kind: str, ref: str):
        """Trusted allocation/independent verifier seam, intentionally no HTTP route."""
        document = record.model_dump(mode="json")
        self.scope_resolver(document["platform_application_ref"], document["environment"])
        self.inventory.insert(document["platform_application_ref"], document["environment"], kind, ref, document)

    def provider(self, binding):
        return self.providers.get(binding.connection_profile_ref)

    def namespace(self, principal, app, environment, ref, action=None):
        return self.record(principal, app, environment, "namespace", ref, TemporalNamespaceBinding, action)

    def execution(self, principal, app, environment, ref, action="temporal:execution:read"):
        row = self.record(principal, app, environment, "execution", ref, TemporalWorkflowView, action)
        # Exact native run is authorized through registered ownership first.
        namespace = self.namespace(principal, app, environment, row.namespace_binding_ref, action)
        binding = self.record(principal, app, environment, "service", row.service_binding_ref, TemporalServiceBinding, action)
        if (namespace.service_binding_ref != row.service_binding_ref
                or namespace.namespace_binding_ref not in binding.namespace_binding_refs):
            raise HTTPException(409, {"code": "BINDING_MISMATCH", "message": "Execution differs from its allocated service and namespace"})
        return row

    def service_view(self, principal, app, environment, ref):
        binding = self.record(principal, app, environment, "service", ref, TemporalServiceBinding)
        source = unavailable(binding.service_binding_ref)
        namespaces = []
        for nsref in binding.namespace_binding_refs:
            ns = self.namespace(principal, app, environment, nsref)
            if ns.service_binding_ref != binding.service_binding_ref:
                raise HTTPException(409, {"code": "BINDING_MISMATCH", "message": "Namespace differs from its service allocation"})
            namespaces.append(TemporalNamespaceView(**ns.model_dump(exclude={"schema_id", "authorization_profile_ref", "starter_identity_ref", "worker_identity_refs", "retention_policy_ref", "codec_policy_ref", "revision", "verification_refs"}), observation=source))
        stored = self.inventory.get(app, environment, "service_view", ref)
        if stored:
            value = TemporalServiceView.model_validate(stored)
            if (value.platform_application_ref, value.environment, value.service_binding_ref) != (app, environment, ref):
                raise HTTPException(409, {"code": "BINDING_MISMATCH", "message": "Service observation does not match allocation"})
            coordinates = ("platform_application_ref", "environment", "namespace_binding_ref",
                           "service_binding_ref", "namespace_name", "aggregate_scope",
                           "queue_binding_refs")
            allocated = {item.namespace_binding_ref: tuple(getattr(item, field) for field in coordinates)
                         for item in namespaces}
            projected = {item.namespace_binding_ref: tuple(getattr(item, field) for field in coordinates)
                         for item in value.namespaces}
            if (len(projected) != len(value.namespaces) or projected != allocated
                    or (value.owner_ref, value.ownership) != (binding.owner_ref, binding.ownership)):
                raise HTTPException(409, {"code": "BINDING_MISMATCH", "message": "Service projection differs from its approved ownership and namespaces"})
            return current_projection(value)
        return TemporalServiceView(platform_application_ref=app, environment=environment, service_binding_ref=ref, owner_ref=binding.owner_ref, ownership=binding.ownership, provider_label="Temporal", desired_versions=TemporalVersions(), observed_versions=Observed(observation=source), connection=Observed(observation=source), namespaces=tuple(namespaces))

    async def observed_service_view(self, principal, app, environment, ref):
        value = self.service_view(principal, app, environment, ref)
        binding = self.record(principal, app, environment, "service", ref, TemporalServiceBinding)
        provider = self.provider(binding)
        if provider is None or not hasattr(provider, "service"):
            return value
        namespaces = [self.namespace(principal, app, environment, item.namespace_binding_ref)
                      for item in value.namespaces if item.namespace_name == provider.namespace_name]
        if len(namespaces) != 1:
            raise HTTPException(409, {"code": "BINDING_MISMATCH", "message": "Provider namespace differs from the approved service allocation"})
        from aigp_console_api.temporal_providers import (
            TemporalBindingMismatch,
            TemporalSourceUnavailable,
        )
        try:
            result = await provider.service()
        except TemporalBindingMismatch:
            raise HTTPException(409, {"code": "BINDING_MISMATCH", "message": "Native namespace differs from its allocation"}) from None
        except TemporalSourceUnavailable:
            return value.model_copy(update={"connection": Observed(observation=unavailable(ref, "APPROVED_CONNECTION_UNAVAILABLE", Availability.UNAVAILABLE))})
        # Native namespace/system RPCs prove connectivity and server version.
        # They do not prove worker health, exporter presence, SDK/UI versions or
        # capability authorization; those stay independently unavailable.
        namespace_views = tuple(item.model_copy(update={"observation": observed(True, item.namespace_binding_ref).observation})
                                if item.namespace_name == provider.namespace_name else item for item in value.namespaces)
        return value.model_copy(update={"connection": observed("reachable", ref),
            "observed_versions": observed(TemporalVersions(server=result["server_version"]), ref),
            "namespaces": namespace_views})

    def cursor(self, principal, app, environment, kind, subject_ref, limit, provider_token, filter_value=None):
        ref = f"cursor:{uuid4()}"
        self.inventory.insert(app, environment, "cursor", ref, {"ref": ref, "principal_fingerprint": self._principal_fingerprint(principal), "kind": kind, "subject_ref": subject_ref, "limit": limit, "filter": filter_value, "provider_token": provider_token, "expires_at": (datetime.now(UTC) + timedelta(minutes=5)).isoformat()})
        return ref

    @staticmethod
    def _principal_fingerprint(principal: ConsolePrincipal):
        return hashlib.sha256(json.dumps({"subject": principal.identity.subject_key, "domain": principal.identity.security_domain_id, "actions": sorted(principal.actions), "scopes": sorted(principal.scope_refs), "action_scopes": {k: sorted(v) for k, v in sorted((principal.action_scope_refs or {}).items())}}, sort_keys=True).encode()).hexdigest()

    def cursor_token(self, principal, app, environment, cursor, kind, subject_ref, limit, filter_value=None):
        if cursor is None:
            return None
        record = self.inventory.get(app, environment, "cursor", cursor)
        if not record or datetime.fromisoformat(record["expires_at"]) <= datetime.now(UTC):
            raise HTTPException(410, {"code": "CURSOR_EXPIRED", "message": "Refresh to continue this page"})
        expected = (self._principal_fingerprint(principal), kind, subject_ref, limit, filter_value)
        actual = (record["principal_fingerprint"], record["kind"], record["subject_ref"], record["limit"], record["filter"])
        if actual != expected:
            raise HTTPException(403, {"code": "CURSOR_SCOPE_DENIED", "message": "Cursor belongs to another query or authority"})
        return record["provider_token"]

    def queue_unavailable(self, binding: TemporalQueueBinding, task_type):
        missing = Observed(observation=unavailable(binding.queue_binding_ref))
        return TemporalQueueView(platform_application_ref=binding.platform_application_ref, environment=binding.environment, queue_binding_ref=binding.queue_binding_ref, namespace_binding_ref=binding.namespace_binding_ref, queue_name=binding.queue_name, task_type=task_type, backlog_count=missing, oldest_age_seconds=missing, arrival_per_second=missing, dispatch_per_second=missing, growth_per_second=missing, coverage="unavailable")

    async def queue_view(self, principal, app, environment, binding, task_type):
        namespace = self.namespace(principal, app, environment, binding.namespace_binding_ref)
        if namespace.service_binding_ref != binding.service_binding_ref:
            raise HTTPException(409, {"code": "BINDING_MISMATCH", "message": "Queue service differs from namespace allocation"})
        service = self.record(principal, app, environment, "service", binding.service_binding_ref, TemporalServiceBinding)
        provider = self.provider(service)
        if provider is None:
            return self.queue_unavailable(binding, task_type)
        if provider.namespace_name != namespace.namespace_name:
            raise HTTPException(409, {"code": "BINDING_MISMATCH", "message": "Provider namespace differs from allocation"})
        from aigp_console_api.temporal_providers import TemporalSourceUnavailable
        try:
            return await provider.queue(binding, task_type, isolated=namespace.aggregate_scope == "isolated_namespace")
        except TemporalSourceUnavailable:
            return self.queue_unavailable(binding, task_type)

    def metric_binding(self, principal, app, environment, ref):
        self.authorize(principal, app, environment, "temporal:metrics:read")
        # Only authoritative exact-key allocations may be metric subjects.
        for kind, model in (("namespace", TemporalNamespaceBinding), ("queue", TemporalQueueBinding), ("worker_view", TemporalWorkerView), ("service", TemporalServiceBinding)):
            document = self.inventory.get(app, environment, kind, ref)
            if document is not None:
                value = model.model_validate(document)
                if (value.platform_application_ref, value.environment) != (app, environment):
                    break
                if hasattr(value, "namespace_binding_ref"):
                    self.namespace(principal, app, environment, value.namespace_binding_ref, "temporal:metrics:read")
                return value
        raise HTTPException(404, {"code": "BINDING_NOT_FOUND", "message": "Metric subject is not allocated to this scope"})


def service_from_environment(state, onboarding=None):
    """Default deployed adapter has scoped durable inventory and no fake provider."""
    def allocation_index(app, environment):
        if onboarding is None:
            return None
        from aigp_console_api.onboarding.service import INDEX_SCOPE, binding_key
        from aigp_console_api.onboarding_contracts import ScopeBindingIndex
        return onboarding.repository.get(INDEX_SCOPE, "binding-index", binding_key(app, environment), ScopeBindingIndex)

    def resolve(app, environment):
        if onboarding is not None:
            from aigp_console_api.onboarding_contracts import EnvironmentBinding
            index = allocation_index(app, environment)
            if index is not None:
                binding = onboarding.repository.get(index.binding_scope_ref, "binding", index.environment_binding_ref, EnvironmentBinding)
                if binding is not None and (binding.application_ref, binding.environment) == (app, environment):
                    return binding.scope_ref
                raise HTTPException(404, {"code": "BINDING_NOT_FOUND", "message": "Application/environment allocation not found"})
        scope = state.scopes.get(app)
        # Existing static adopters used a display value in ScopeRef.environment.
        # The requested environment still has to be an exact registered scope.
        known_environment = environment in state.scopes
        compatible = {None, environment, environment.removeprefix("environment:")}
        if scope is None or scope.environment not in compatible or not known_environment:
            raise HTTPException(404, {"code": "BINDING_NOT_FOUND", "message": "Application/environment allocation not found"})
        return app
    def authorized_resolve(app, environment, principal, action):
        if allocation_index(app, environment) is not None:
            # Public reads use the full common authority path, including its
            # security-domain boundary. The private allocator resolver is only
            # suitable for trusted registration, never caller disclosure.
            return onboarding.resolve_scope(app, environment, principal, action=action).scope_ref
        scope = resolve(app, environment)
        principal.require(action, scope)
        return scope
    table = os.getenv("AIGP_CONSOLE_STATE_TABLE")
    if table:
        import boto3
        inventory = DynamoTemporalInventory(boto3.resource("dynamodb", region_name=os.getenv("AWS_REGION")).Table(table))
    else:
        inventory = MemoryTemporalInventory()
    return TemporalOperationsService(inventory, resolve, authorized_scope_resolver=authorized_resolve)
