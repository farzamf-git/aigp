"""Exact-partition, content-free consumer observation feed; never native discovery."""

from __future__ import annotations

from datetime import UTC, datetime, timedelta
from decimal import Decimal
from typing import Annotated, Literal

from pydantic import AwareDatetime, Field, model_validator

from agentic_harness.shared.contracts import ImmutableSchema
from aigp_console_api.budget_contracts import BudgetBalanceDetails
from aigp_console_api.onboarding.canonical import content_digest

Ref = Annotated[str, Field(min_length=1, max_length=512)]
DEFAULT_OBSERVATION_RETENTION_SECONDS = 30 * 86400
MINIMUM_OBSERVATION_RETENTION_SECONDS = 86400
MAXIMUM_OBSERVATION_RETENTION_SECONDS = 90 * 86400


def validate_observation_retention(seconds):
    if type(seconds) is not int or not MINIMUM_OBSERVATION_RETENTION_SECONDS <= seconds <= MAXIMUM_OBSERVATION_RETENTION_SECONDS:
        raise ValueError("Consumer observation retention must be a reviewed one-to-ninety-day duration")
    return seconds


class ConsumerProjectionBinding(ImmutableSchema):
    binding_ref: Ref
    application_ref: Ref
    environment: str = Field(pattern=r"^environment:", max_length=512)
    scope_ref: Ref
    table_arn: str = Field(pattern=r"^arn:aws(?:-[^:]+)?:dynamodb:[a-z0-9-]+:[0-9]{12}:table/[A-Za-z0-9_.-]{3,255}$")
    partition_key_name: str = Field(default="pk", pattern=r"^[A-Za-z][A-Za-z0-9_]{0,254}$")
    sort_key_name: str = Field(default="sk", pattern=r"^[A-Za-z][A-Za-z0-9_]{0,254}$")
    partition_value: str = Field(min_length=1, max_length=1024)
    resource_refs: tuple[Ref, ...] = Field(min_length=1, max_length=128)
    permitted_sources: tuple[Ref, ...] = Field(min_length=1, max_length=32)
    permitted_cost_kinds: tuple[Literal["reservation", "priced-usage", "shared-infrastructure", "billed", "unclassified"], ...] = Field(
        default=("reservation", "priced-usage", "shared-infrastructure", "unclassified"), min_length=1, max_length=5)
    permitted_operations: tuple[str, ...] = Field(default=(), max_length=64)
    maximum_pages: int = Field(default=4, ge=1, le=8, strict=True)
    page_size: int = Field(default=100, ge=1, le=250, strict=True)
    freshness_seconds: int = Field(default=300, ge=30, le=3600, strict=True)

    @model_validator(mode="after")
    def exact_binding(self):
        for values in (self.resource_refs, self.permitted_sources, self.permitted_operations, self.permitted_cost_kinds):
            if len(values) != len(set(values)):
                raise ValueError("Consumer feed authority must have unique approved references")
        if self.partition_key_name == self.sort_key_name:
            raise ValueError("Consumer feed key fields must differ")
        if any(ord(c) < 32 or ord(c) == 127 for c in self.partition_value):
            raise ValueError("Consumer feed partition must be bounded printable text")
        return self


class CostPayload(ImmutableSchema):
    kind: Literal["reservation", "priced-usage", "shared-infrastructure", "billed", "unclassified"]
    amount: Decimal = Field(ge=0, allow_inf_nan=False)
    currency: str = Field(pattern=r"^[A-Z]{3}$")
    window_start: AwareDatetime
    window_end: AwareDatetime
    ledger_ref: Ref
    ledger_event_ref: Ref
    price_version: Ref | None = None
    attribution_rule_ref: Ref | None = None


class BudgetPayload(BudgetBalanceDetails):
    budget_ref: Ref
    scope: Literal["application", "tenant", "workload", "agent", "user", "workflow"]
    period: Literal["request", "workflow", "day", "month"]
    currency: str = Field(pattern=r"^[A-Z]{3}$")
    limit: Decimal = Field(gt=0, allow_inf_nan=False)
    reserved: Decimal = Field(ge=0, allow_inf_nan=False)
    usage: Decimal = Field(ge=0, allow_inf_nan=False)
    supported_actions: tuple[Literal["notify", "reject", "throttle", "fallback"], ...] = Field(min_length=1, max_length=4)
    configured_action: Literal["notify", "reject", "throttle", "fallback"]

    @model_validator(mode="after")
    def actual_supported_action(self):
        if len(self.supported_actions) != len(set(self.supported_actions)) or self.configured_action not in self.supported_actions:
            raise ValueError("Observed budget action must be supported by its approved owner")
        return self


class TracePayload(ImmutableSchema):
    trace_ref: Ref
    span_ref: Ref
    parent_span_ref: Ref | None = None
    operation: str = Field(pattern=r"^[A-Za-z][A-Za-z0-9_.:-]{0,127}$")
    started_at: AwareDatetime
    ended_at: AwareDatetime
    status: Literal["ok", "error"]


class MetricPayload(ImmutableSchema):
    metric: Literal["requests", "errors", "duration", "tokens"]
    value: Decimal = Field(ge=0, allow_inf_nan=False)
    unit: Literal["Count", "Milliseconds"]
    statistic: Literal["Sum", "p95"]
    window_start: AwareDatetime
    window_end: AwareDatetime


class HealthPayload(ImmutableSchema):
    status: Literal["healthy", "degraded", "unhealthy"]
    reason_code: str = Field(pattern=r"^[A-Za-z][A-Za-z0-9_.:-]{0,127}$")


class ConsumerObservation(ImmutableSchema):
    schema_version: Literal["aigp.consumer-observation.v1"] = "aigp.consumer-observation.v1"
    event_ref: Ref
    event_type: Literal["cost", "trace", "metric", "health", "budget"]
    application_ref: Ref
    environment: Ref
    scope_ref: Ref
    resource_ref: Ref
    owner_ref: Ref
    source: Ref
    evidence_class: Literal["provider-live", "local-deterministic", "source-reviewed"]
    billing_class: Literal["application-usage", "validation-canary", "platform-overhead"]
    observed_at: AwareDatetime
    expires_at: AwareDatetime
    release_ref: Ref | None = None
    payload: CostPayload | TracePayload | MetricPayload | HealthPayload | BudgetPayload

    @model_validator(mode="after")
    def closed_observation(self):
        types = {"cost": CostPayload, "trace": TracePayload, "metric": MetricPayload, "health": HealthPayload, "budget": BudgetPayload}
        if not isinstance(self.payload, types[self.event_type]):
            raise ValueError("Consumer observation payload differs from its event type")
        if self.expires_at <= self.observed_at:
            raise ValueError("Consumer observation expiry must advance")
        if isinstance(self.payload, (CostPayload, MetricPayload)) and (
            self.payload.window_end <= self.payload.window_start
            or self.payload.window_end > self.observed_at
        ):
            raise ValueError("Consumer observation window is invalid")
        if isinstance(self.payload, CostPayload):
            if self.payload.ledger_event_ref != self.event_ref:
                raise ValueError("Cost event must bind its exact idempotent ledger event")
            if self.payload.kind == "shared-infrastructure" and self.payload.attribution_rule_ref is None:
                raise ValueError("Shared infrastructure requires an approved attribution rule")
        if isinstance(self.payload, BudgetPayload) and (
            self.payload.window_start is not None and self.payload.window_start > self.observed_at
        ):
            raise ValueError("Budget accounting window cannot start after observation")
        if isinstance(self.payload, TracePayload) and (
            self.payload.ended_at < self.payload.started_at
            or self.payload.ended_at > self.observed_at
        ):
            raise ValueError("Consumer span times are invalid")
        if isinstance(self.payload, MetricPayload) and (
            (self.payload.metric == "duration" and (self.payload.unit, self.payload.statistic) != ("Milliseconds", "p95"))
            or (self.payload.metric != "duration" and (self.payload.unit, self.payload.statistic) != ("Count", "Sum"))
        ):
            raise ValueError("Consumer metric units/statistic differ from its measurement")
        return self


class ConsumerProjectionReader:
    """Queries only deployment-approved exact partitions, with bounded pagination."""

    def __init__(self, bindings, *, clients=None, now=None, retention_seconds=DEFAULT_OBSERVATION_RETENTION_SECONDS):
        self.bindings = tuple(bindings)
        keys = {(b.application_ref, b.environment, b.scope_ref, b.binding_ref) for b in self.bindings}
        if len(keys) != len(self.bindings):
            raise ValueError("Consumer projection bindings must be unique")
        self.clients = dict(clients or {})
        self.now = now or (lambda: datetime.now(UTC))
        self.retention_seconds = validate_observation_retention(retention_seconds)

    def approved(self, application_ref, environment, resource_ref=None):
        matches = tuple(binding for binding in self.bindings
                        if application_ref in {binding.application_ref, binding.scope_ref}
                        and binding.environment == environment
                        and (resource_ref is None or resource_ref in binding.resource_refs))
        if not matches or len(matches) > 8:
            raise ValueError("Consumer observation requires an exact approved application/resource scope")
        if len({(b.application_ref, b.environment, b.scope_ref) for b in matches}) != 1:
            raise ValueError("Consumer observation aliases cannot join different scopes")
        return matches

    def query(self, *, application_ref, environment, resource_ref=None, limit=250):
        if type(limit) is not int or not 1 <= limit <= 250:
            raise ValueError("Consumer observation query limit must be bounded")
        bindings = self.approved(application_ref, environment, resource_ref)
        stamp, rows, truncated = self.now(), {}, False
        for binding in bindings:
            arn = binding.table_arn.split(":")
            region, table = arn[3], arn[5].removeprefix("table/")
            client = self.clients.get(binding.table_arn)
            if client is None:
                import boto3

                from agentic_harness.shared.aws import sdk_config
                client = boto3.client("dynamodb", region_name=region, config=sdk_config(connect_timeout=2, read_timeout=3, total_max_attempts=1))
            if getattr(getattr(client, "meta", None), "region_name", region) != region:
                raise ValueError("Consumer projection client differs from the approved Region")
            continuation, seen = None, set()
            for _ in range(binding.maximum_pages):
                arguments = dict(
                    TableName=table, KeyConditionExpression="#pk = :partition",
                    ExpressionAttributeNames={"#pk": binding.partition_key_name},
                    ExpressionAttributeValues={":partition": {"S": binding.partition_value}},
                    ConsistentRead=True, Limit=min(binding.page_size, limit), ScanIndexForward=False,
                )
                if continuation is not None:
                    arguments["ExclusiveStartKey"] = continuation
                response = client.query(**arguments)
                from boto3.dynamodb.types import TypeDeserializer
                deserializer = TypeDeserializer()
                items = response.get("Items", ())
                if not isinstance(items, list) or len(items) > min(binding.page_size, limit):
                    raise ValueError("Consumer feed returned an unbounded result page")
                for item in items:
                    value = {key: deserializer.deserialize(native) for key, native in item.items()}
                    if value.pop(binding.partition_key_name, None) != binding.partition_value:
                        raise ValueError("Consumer feed returned another partition")
                    sort_key = value.pop(binding.sort_key_name, None)
                    ttl = value.pop("ttl", None)
                    row = ConsumerObservation.model_validate(value)
                    retained_until = row.observed_at + timedelta(seconds=self.retention_seconds)
                    # Legacy producers tied storage TTL to proof expiry. Accept their
                    # exact format without promising recovery of already deleted data.
                    # New storage TTL is deterministic and independent of freshness.
                    if ttl is not None and (
                        isinstance(ttl, bool) or not isinstance(ttl, (int, Decimal))
                        or ttl not in {int(row.expires_at.timestamp()), int(retained_until.timestamp())}
                    ):
                        raise ValueError("Consumer TTL must match approved retention or exact legacy expiry")
                    if not isinstance(sort_key, str) or sort_key != row.event_ref:
                        raise ValueError("Consumer event sort key differs from its stable event identity")
                    if ((row.application_ref, row.environment, row.scope_ref) !=
                        (binding.application_ref, binding.environment, binding.scope_ref)
                        or row.resource_ref not in binding.resource_refs
                        or row.source not in binding.permitted_sources
                        or isinstance(row.payload, CostPayload) and row.payload.kind not in binding.permitted_cost_kinds
                        or row.observed_at > stamp
                        or (row.expires_at - row.observed_at).total_seconds() > binding.freshness_seconds
                        or isinstance(row.payload, TracePayload)
                        and row.payload.operation not in binding.permitted_operations):
                        raise ValueError("Consumer feed violates its exact approved source/scope/window")
                    old = rows.get(row.event_ref)
                    if old is not None and old != row:
                        raise ValueError("Consumer event identity contains conflicting content")
                    # DynamoDB TTL deletion is asynchronous. Rows without TTL from
                    # approved external producers obey the same bounded read horizon.
                    if retained_until <= stamp:
                        continue
                    rows[row.event_ref] = row
                continuation = response.get("LastEvaluatedKey")
                if continuation is None:
                    break
                if (not isinstance(continuation, dict)
                        or set(continuation) != {binding.partition_key_name, binding.sort_key_name}
                        or continuation[binding.partition_key_name] != {"S": binding.partition_value}
                        or not isinstance(continuation[binding.sort_key_name].get("S"), str)):
                    raise ValueError("Consumer feed pagination changed its approved partition")
                marker = content_digest(continuation)
                if marker in seen:
                    raise ValueError("Consumer feed pagination repeated a continuation")
                seen.add(marker)
                if len(rows) >= limit:
                    truncated = True
                    break
            truncated |= continuation is not None
        ordered = tuple(sorted(rows.values(), key=lambda row: (row.observed_at, row.event_ref), reverse=True))
        return ordered[:limit], truncated or len(ordered) > limit


__all__ = ["ConsumerObservation", "ConsumerProjectionBinding", "ConsumerProjectionReader"]
