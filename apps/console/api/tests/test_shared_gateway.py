"""Controlled local native-port tests; these do not claim AWS live evidence."""

import base64
import copy
import io
import json
import logging
import math
import re
import tomllib
from datetime import UTC, datetime, timedelta
from decimal import Decimal
from pathlib import Path
from types import SimpleNamespace

import jwt
import pytest
import yaml
from botocore.exceptions import ClientError
from cryptography.hazmat.primitives.asymmetric import rsa

from agentic_harness.control_plane.routing.resilience.fleet import TargetAvailabilityOverride
from agentic_harness.core.bundle_guardrails import GuardrailSettings
from agentic_harness.core.clock import FixedClock
from agentic_harness.core.control_bundle import (
    GatewayBudget,
    GuardrailRef,
    ModelRequestLimits,
    model_request_schema,
    model_request_shape,
)
from agentic_harness.core.refusals import REFUSAL_CATALOGUE
from agentic_harness.governance.finops import InMemoryBudgetLedger
from agentic_harness.governance.finops.integrations.gateway import InMemoryGatewayCorrelationStore
from apps.console.api.tests.aws_shapes import shaped
from aigp_console_api.providers.aws.override_reader import (
    POLL_SECONDS,
    STALENESS_BOUND_SECONDS,
    AppConfigDocumentReader,
    ClientControl,
    EnforcedBundle,
    GatewayHead,
    GatewayOverrides,
    HeadPin,
    OverridesStale,
)
from aigp_console_api.providers.aws.shared_gateway import (
    ROUTE_IDENTITY,
    RUNTIME_CLIENT_ID_HEADER,
    RUNTIME_USER_ID_HEADER,
    BoundCorrelation,
    CognitoMachineVerifier,
    DynamoDBClientRpcCorrelation,
    DynamoDBGatewayRouting,
    DynamoDBObservationWriter,
    DynamoDBUsageReader,
    SharedGatewayHost,
    client_rpc_ref,
    http_route,
)
from aigp_console_api.providers.aws.shared_gateway_configuration import (
    UPDATE_GATEWAY_FIELDS,
    SharedGatewayConfiguration,
    client_configuration_digest,
    client_version,
    interceptor_update_request,
)
from aigp_console_api.providers.aws.shared_gateway_receipts import actual_amount, validate_schema

NOW = datetime.now(UTC).replace(microsecond=0)
ACCOUNT = "123456789012"
REGION = "us-west-2"
GATEWAY = f"arn:aws:bedrock-agentcore:{REGION}:{ACCOUNT}:gateway/gateway1"


def table(name):
    """The ARN of a DynamoDB table in the test account."""
    return f"arn:aws:dynamodb:{REGION}:{ACCOUNT}:table/{name}"


def closed(properties):
    """A closed JSON schema object: every property required, no others."""
    return {"type": "object", "properties": properties, "required": list(properties), "additionalProperties": False}


def config():
    """The shared gateway configuration used by most tests."""
    receipt = closed({
        "calls": {"type": "integer", "minimum": 1, "maximum": 16},
        "sources": {"type": "integer", "minimum": 1, "maximum": 100},
        "amount": {"type": "string", "maxLength": 64},
        "basis": {"type": "string", "maxLength": 64, "const": "reviewed-api-price"},
        "provider_billing_final": {"type": "boolean", "const": False}})
    clients = []
    for name in ("alpha", "beta"):
        clients.append({
            "client_id": name, "required_scopes": ["aigp/invoke"], "application_ref": "application:" + name,
            "environment": "environment:prod", "scope_ref": "scope:" + name,
            "spoke_ref": "spoke:" + name,
            "agent_ref": "agent:" + name, "owner_ref": "team:" + name, "resource_ref": GATEWAY,
            "release_ref": "release:1", "billing_class": "application-usage",
            "allocation": {"application": "application:" + name, "environment": "environment:prod",
                           "use_case": "use-case:" + name, "agent_ref": "agent:" + name, "policy_ref": "policy:" + name},
            "ledger_table_arn": table(name + "-ledger"), "correlation_table_arn": table(name + "-correlation"),
            "projection": {"binding_ref": "projection:" + name, "application_ref": "application:" + name,
                           "environment": "environment:prod", "scope_ref": "scope:" + name,
                           "table_arn": table(name + "-projection"), "partition_value": "scope:" + name,
                           "resource_refs": [GATEWAY], "permitted_sources": ["aws:shared-gateway"],
                           "permitted_operations": ["tools.call", "tools.list", "initialize", "ping", "notifications.initialized"]},
            "gateway_component": {"component_ref": "component:gateway", "kind": "gateway",
                                  "service": "bedrock-agentcore", "operation": "InvokeGateway",
                                  "price_version": "price:gateway:1", "price_source_ref": "reviewed:gateway",
                                  "unit_price_usd": "0.000005"},
            "tools": [{"name": name + "___query", "target_id": "target-" + name,
                       "argument_schema": closed({"days": {"type": "integer", "minimum": 1, "maximum": 31}}),
                       "components": [{"component_ref": "component:tool", "kind": "tool",
                                       "service": "approved-provider", "operation": "query",
                                       "price_version": "price:query:1", "price_source_ref": "reviewed:api",
                                       "unit_price_usd": "0.01", "receipt_pointer": "/usage", "receipt_schema": receipt,
                                       "amount_pointer": "/usage/amount",
                                       "factors": [{"pointer": "/usage/calls", "maximum": 16},
                                                   {"pointer": "/usage/sources", "maximum": 1}]}]}]})
    return {"account_id": ACCOUNT, "region": REGION, "gateway_arn": GATEWAY,
            "issuer": f"https://cognito-idp.{REGION}.amazonaws.com/{REGION}_Pool1",
            "routing_table_arn": table("routing"), "clients": clients}


class Routing:
    """In-memory gateway routing table, idempotent per request like DynamoDBGatewayRouting."""
    def __init__(self):
        self.items = {}

    def claim(self, request_id, document, _ttl):
        """Claim a request route; a repeat claim with the same identity within the TTL succeeds."""
        if request_id in self.items:  # idempotent for the same request, like DynamoDBGatewayRouting (G-1)
            existing = self.items[request_id]
            return all(existing.get(key) == document.get(key) for key in ROUTE_IDENTITY) \
                and NOW < datetime.fromisoformat(existing["started_at"]) + timedelta(seconds=_ttl)
        self.items[request_id] = dict(document, status="pending")
        return True

    def admitted(self, request_id, digest):
        """Mark the request admitted under the configuration digest."""
        assert self.items[request_id]["configuration_digest"] == digest
        assert self.items[request_id]["status"] in ("pending", "admitted")
        self.items[request_id]["status"] = "admitted"

    def get(self, request_id):
        """Return the request's route, if any."""
        return self.items.get(request_id)

    def settlement_time(self, request_id, digest):
        """Return a settlement time one second after now."""
        assert self.items[request_id]["configuration_digest"] == digest
        return NOW + timedelta(seconds=1)

    def mark_outcome_unknown(self, request_id, digest):
        """Mark the request's outcome unknown under the configuration digest."""
        assert self.items[request_id]["configuration_digest"] == digest
        self.items[request_id]["outcome"] = "outcome_unknown"


class Static:
    """A fresh AppConfig document; tests swap ``document`` to model a new deployment."""

    def __init__(self, document):
        self.document = document

    def current(self):
        """Return the configured document, or raise it."""
        if isinstance(self.document, Exception):
            raise self.document
        return self.document

    def poll_age_seconds(self):
        """Report a fresh poll."""
        return 1.0


class DurableLedger(InMemoryBudgetLedger):
    """In-memory budget ledger that records reservations and commits like the DynamoDB ledger."""
    def __init__(self):
        super().__init__()
        self.events, self._requests = {}, []

    def reserve(self, request, **kwargs):
        """Record the reservation request, then reserve."""
        self._requests.append(request)  # the reservation requests as the DynamoDB ledger receives them
        return super().reserve(request, **kwargs)

    def commit_with_usage(self, reservation, amount, event):
        """Commit once per usage event; a repeat event returns the first commit."""
        previous = self.events.get(event.event_id)
        if previous is not None:
            assert previous == event
        result = self.commit(reservation, amount)
        self.events[event.event_id] = event
        return result


class Projection:
    """In-memory usage projection keyed by event ref."""
    def __init__(self):
        self.rows = {}

    def put(self, row):
        """Store the row once per event ref."""
        previous = self.rows.get(row.event_ref)
        assert previous is None or previous == row
        self.rows[row.event_ref] = row


class AliasTable:
    """Faithful conditional native key behavior, including consistent reads."""

    def __init__(self):
        self.items, self.writes, self.reads = {}, [], []

    def put_item(self, *, Item, ConditionExpression):
        """Create the request item if absent."""
        assert ConditionExpression == "attribute_not_exists(request_id)"
        self.writes.append(copy.deepcopy(Item))
        if Item["request_id"] in self.items:
            raise ClientError({"Error": {"Code": "ConditionalCheckFailedException"}}, "PutItem")
        self.items[Item["request_id"]] = copy.deepcopy(Item)

    def get_item(self, *, Key, ConsistentRead):
        """Return the request item with a consistent read."""
        assert ConsistentRead is True and set(Key) == {"request_id"}
        self.reads.append(copy.deepcopy(Key))
        item = self.items.get(Key["request_id"])
        return {} if item is None else {"Item": copy.deepcopy(item)}

    def update_item(self, *, Key, UpdateExpression, ConditionExpression, ExpressionAttributeValues):
        """Cache the response body until the given time."""
        assert UpdateExpression == "SET cached_response = :body, cached_until = :until"
        values, item = ExpressionAttributeValues, self.items.get(Key["request_id"])
        if item is None or item["native_request_id"] != values[":native"] \
                or item["request_body_digest"] != values[":digest"] or "cached_response" in item:
            raise ClientError({"Error": {"Code": "ConditionalCheckFailedException"}}, "UpdateItem")
        item.update(cached_response=values[":body"], cached_until=values[":until"])


class Queue:
    """SQS stand-in: delivers each message to the sweeper at once; a failure keeps it pending."""

    def __init__(self):
        self.host, self.pending = None, []

    def __call__(self, message):
        self.pending.append(message)
        self.drain()

    def drain(self):
        """Deliver each pending observation; one that fails stays pending."""
        for message in list(self.pending):
            try:
                self.host.observe(message)
                self.pending.remove(message)
            except RuntimeError:
                pass


ENFORCED = EnforcedBundle(bundle_digest="sha256:" + "a" * 64, catalog_digest="sha256:" + "c" * 64)


class OutboxCorrelation(InMemoryGatewayCorrelationStore):
    """In-memory correlation plus the observation outbox row written atomically with settlement."""

    def __init__(self, **kwargs):
        super().__init__(**kwargs)
        self.outbox = {}

    def mark_settled_with_observation(self, request_id, **kwargs):
        """Settle the request and queue its observation in the outbox."""
        record = self.mark_settled(request_id, **kwargs)
        self.outbox[request_id] = "pending"
        return record

    def pending_observations(self, *, limit=100):
        """The request IDs whose observations are still pending."""
        return tuple(key for key, status in self.outbox.items() if status == "pending")[:limit]

    def observed(self, request_id):
        """Mark the request's observation as written."""
        if request_id in self.outbox:
            self.outbox[request_id] = "observed"


def version(h, name, enforced=ENFORCED):
    """The client's configuration version under the enforced set."""
    return client_version(h.configuration, h.clients[name], enforced)


# Control's Gateway caps (the enforced hub bundle's gateway_budget, resolved onto every client by the outbox).
CAPS = GatewayBudget.model_validate({"single_request_limit_usd": "0.160005", "limits": [
    {"level": level, "window": "day", "amount_usd": "10"} for level in ("use_case", "agent")]})


# Control's model request limits (the enforced hub bundle's model_request, resolved onto every client by the outbox).
LIMITS = ModelRequestLimits.model_validate(json.loads(
    (Path(__file__).resolve().parents[4] / "apps/console/infra/config/np-hub-v4.json").read_text(
        encoding="utf-8"))["model_request"])


def model_body(max_tokens=64):
    """The smallest InvokeModel body the agent sends on a model route (model_request_schema's shape)."""
    text = [{"type": "text", "text": "hi"}]
    return {"anthropic_version": "bedrock-2023-05-31", "system": text, "max_tokens": max_tokens,
            "messages": [{"role": "user", "content": text}]}


def head_for(approved, enforced=ENFORCED, caps=CAPS, limits=LIMITS, **binding):
    """A gateway head for the approved tool with the given caps, limits and binding."""
    return GatewayHead(enforced=enforced, clients={approved.binding_key(client): ClientControl(
        binding=binding.get(client.client_id, "verified"), versions=(client_version(approved, client, enforced),),
        gateway_budget=caps, model_request=limits) for client in approved.clients})


def host(configuration=None):

    """A shared gateway host wired to in-memory routing, ledgers and observations."""
    approved = SharedGatewayConfiguration.model_validate(configuration or config())
    ledgers = {approved.binding_key(client): DurableLedger() for client in approved.clients}
    correlations = {name: OutboxCorrelation(clock=lambda: int(NOW.timestamp())) for name in ledgers}
    projections = {name: Projection() for name in ledgers}
    verifier = SimpleNamespace(verify=lambda headers: (headers["authorization"], frozenset({"aigp/invoke"}), None))
    queue = Queue()
    queue.host = SharedGatewayHost(
        approved, verifier=verifier, routing=Routing(), ledgers=ledgers,
        correlations=correlations, projections=projections,
        head=Static(head_for(approved)), overrides=Static(GatewayOverrides()),
        usage_readers={name: ledger.events.get for name, ledger in ledgers.items()},
        rpc_aliases={approved.binding_key(client): DynamoDBClientRpcCorrelation(
            AliasTable(), client, client_configuration_digest(approved, client), now=lambda: NOW)
                    for client in approved.clients},
        observations=queue, now=lambda: NOW)
    return queue.host


def context(identity="native-request-1"):
    """A Lambda context carrying the native request ID."""
    return SimpleNamespace(client_context=SimpleNamespace(custom={"REQUEST_ID": identity}), aws_request_id="lambda-id")


def request(client="alpha", method="tools/call", params=None):
    """An interceptor request event for a JSON-RPC MCP call from a client."""
    body = {"jsonrpc": "2.0", "id": "rpc-1", "method": method}
    body["params"] = params if params is not None else (
        {"name": client + "___query", "arguments": {"days": 7}} if method == "tools/call" else {})
    return {"mcp": {"gatewayRequest": {"headers": {"authorization": client}, "body": body}}}


def response(*, calls=2, sources=1, amount="0.02", identifier="rpc-1", result=None):
    """An interceptor response event with the given usage receipt and result."""
    if result is None:
        result = {"structuredContent": {"total_usd": "1234567", "usage": {
            "calls": calls, "sources": sources, "amount": amount,
            "basis": "reviewed-api-price", "provider_billing_final": False}}, "isError": False}
    return {"mcp": {"gatewayResponse": {"statusCode": 200, "body": {
        "jsonrpc": "2.0", "id": identifier, "result": result}}}}


def allowed(output):
    """Whether the interceptor let the MCP request through untransformed."""
    response = output["mcp"].get("transformedGatewayResponse")
    return response is None or response["statusCode"] == 200


def test_two_applications_real_sdk_reservations_settlement_outbox_and_projection():
    h = host()
    for index, name in enumerate(("alpha", "beta")):
        ctx = context("native-" + str(index))
        assert allowed(h.request(request(name), ctx))
        record = h.correlations[name].get("native-" + str(index))
        descriptors = record.document["metadata"]["components"]
        assert {item["reservation_id"] for item in descriptors} == {
            item["reservation_id"] for item in record.document["reservations"]}
        native_response = response()
        released = h.response(native_response, ctx)
        assert released["mcp"]["transformedGatewayResponse"] == native_response["mcp"]["gatewayResponse"]
        assert h.correlations[name].get("native-" + str(index)).status == "settled"
        events = tuple(h.ledgers[name].events.values())
        assert sum(event.estimate.amount for event in events) == Decimal("0.020005")
        assert all(event.allocation.application == "application:" + name for event in events)
        assert len(h.projections[name].rows) == 4  # two costs, one request, one span
        # A response retry reuses the immutable SDK outbox; it cannot charge again.
        assert h.response(native_response, ctx) == released
        assert len(h.projections[name].rows) == 4
    assert not set(h.ledgers["alpha"].events) & set(h.ledgers["beta"].events)


@pytest.mark.parametrize("encoded", [False, True])
@pytest.mark.parametrize("identity", [("gamma", frozenset({"aigp/invoke"})), ("alpha", frozenset({"aigp/invoke", "openid"}))])
def test_an_unapproved_identity_is_a_403_refusal_addressed_to_the_callers_rpc_id(encoded, identity):
    """Live B1 (2026-11-11): the refusal answered id null and the Gateway turned it into HTTP 500."""
    h, event = host(), request()
    h.verifier = SimpleNamespace(verify=lambda headers: (*identity, None))
    if encoded:
        event["mcp"]["gatewayRequest"]["body"] = json.dumps(event["mcp"]["gatewayRequest"]["body"])
    refused = h.request(event, context())["mcp"]["transformedGatewayResponse"]
    assert refused["statusCode"] == 403
    assert refused["body"]["id"] == "rpc-1" and refused["body"]["error"]["message"] == "ADMISSION_DENIED"
    assert refused["body"]["error"]["data"]["request_id"] == "native-request-1"
    assert h.routing.items == {}


def agent_config():
    """alpha's binding also admits its Runtime agent's own machine client (Token Vault M2M) on alpha___agent."""
    configuration = config()
    alpha = configuration["clients"][0]
    alpha["tools"].append({**alpha["tools"][0], "name": "alpha___agent"})
    alpha["agent_client"] = {"client_id": "alphaagent", "required_scopes": ["aigp/agent"], "tools": ["alpha___agent"]}
    return configuration


def as_identity(h, scopes):
    """Make the host's verifier accept the token with the given scopes."""
    h.verifier = SimpleNamespace(verify=lambda headers: (headers["authorization"], frozenset(scopes), None))


def test_agent_client_acts_in_its_binding_on_its_own_routes_only():
    """Hop Runtime -> Gateway: the agent's M2M identity is admitted with its exact scopes into the binding's
    ledger and correlation, and only on its routes; the binding client keeps the rest."""
    h = host(agent_config())
    as_identity(h, {"aigp/agent"})
    event = request()
    event["mcp"]["gatewayRequest"]["headers"]["authorization"] = "alphaagent"
    event["mcp"]["gatewayRequest"]["body"]["params"]["name"] = "alpha___agent"
    assert allowed(h.request(event, context("agent-1")))
    assert h.correlations["alpha"].get("agent-1") is not None
    assert h.routing.items["agent-1"]["client_id"] == "alpha"
    # The agent cannot call the binding client's routes, and the binding client cannot call the agent's.
    event["mcp"]["gatewayRequest"]["body"]["params"]["name"] = "alpha___query"
    assert not allowed(h.request(event, context("agent-2")))
    as_identity(h, {"aigp/invoke"})
    user = request()
    user["mcp"]["gatewayRequest"]["body"]["params"]["name"] = "alpha___agent"
    assert not allowed(h.request(user, context("user-1")))
    own = request()
    own["mcp"]["gatewayRequest"]["body"]["id"] = "rpc-2"  # one RPC-id namespace per binding
    assert allowed(h.request(own, context("user-2")))


@pytest.mark.parametrize("scopes", [{"aigp/invoke"}, {"aigp/agent", "aigp/invoke"}])
def test_agent_client_with_other_scopes_is_refused(scopes):
    h = host(agent_config())
    as_identity(h, scopes)
    event = request()
    event["mcp"]["gatewayRequest"]["headers"]["authorization"] = "alphaagent"
    event["mcp"]["gatewayRequest"]["body"]["params"]["name"] = "alpha___agent"
    assert h.request(event, context())["mcp"]["transformedGatewayResponse"]["statusCode"] == 403
    assert h.routing.items == {}


@pytest.mark.parametrize("agent", [
    {"client_id": "alpha", "required_scopes": ["aigp/agent"], "tools": ["alpha___agent"]},
    {"client_id": "beta", "required_scopes": ["aigp/agent"], "tools": ["alpha___agent"]},
    {"client_id": "alphaagent", "required_scopes": ["aigp/agent"], "tools": ["alpha___unknown"]},
    {"client_id": "alphaagent", "required_scopes": ["aigp/agent"], "tools": ["alpha___agent", "alpha___query"]},
])
def test_agent_client_must_be_a_distinct_identity_on_a_strict_route_subset(agent):
    configuration = agent_config()
    configuration["clients"][0]["agent_client"] = agent
    with pytest.raises(ValueError):
        SharedGatewayConfiguration.model_validate(configuration)


@pytest.mark.parametrize("mutation", [
    lambda e: e["mcp"]["gatewayRequest"]["body"]["params"].update(name="beta___query"),
    lambda e: e["mcp"]["gatewayRequest"]["body"]["params"]["arguments"].update(application="application:beta"),
    lambda e: e["mcp"]["gatewayRequest"].update(targetId="target-beta"),
    lambda e: e["mcp"]["gatewayRequest"]["body"].update(method="resources/list"),
    lambda e: e["mcp"]["gatewayRequest"]["body"].update(id=True),
    lambda e: e["mcp"]["gatewayRequest"]["body"].update(jsonrpc="1.0"),
    lambda e: e["mcp"]["gatewayRequest"]["body"]["params"]["arguments"].update(days=1000),
])
def test_wrong_route_payload_spoof_and_contract_fail_before_money(mutation):
    h, event = host(), request()
    mutation(event)
    assert not allowed(h.request(event, context()))
    assert h.routing.items == {}
    assert h.ledgers["alpha"]._reservations == {}
    assert h.ledgers["beta"]._reservations == {}


def test_native_identity_required_and_gateway_retry_is_charged_once():
    h = host()
    assert not allowed(h.request(dict(request(), requestId="spoofed"), SimpleNamespace(aws_request_id="lambda-id")))
    assert allowed(h.request(request(), context()))
    # T2 (a): a Gateway retry with the same request digest continues into the SDK path, same holds.
    assert allowed(h.request(request(), context()))
    assert len(h.ledgers["alpha"]._reservations) == 2
    assert allowed(h.response(response(), context()))
    assert sum(h.ledgers["alpha"]._actuals.values()) == Decimal("0.020005")
    # Once settled, the same request ID never dispatches again.
    assert refusal(h.request(request(), context()))[0] == 409
    assert len(h.ledgers["alpha"]._reservations) == 2


def test_lost_correlation_write_keeps_orphan_holds_and_sdk_reconciles():
    h = host()
    def unavailable(*_args, **_kwargs):
        raise RuntimeError("controlled lost write")
    h.correlations["alpha"].put_if_absent = unavailable
    assert not allowed(h.request(request(), context()))
    assert all(row.status == "reserved" for row in h.ledgers["alpha"]._reservations.values())
    h.now = lambda: NOW + timedelta(seconds=1000)
    # The SDK local ledger owns its own wall clock, like the native provider.
    # Advance the controlled expiration records rather than sleeping in this gate.
    h.ledgers["alpha"]._gateway_expirations = {
        key: NOW - timedelta(seconds=1) for key in h.ledgers["alpha"]._gateway_expirations}
    result = h.reconcile()["alpha"]
    assert result.settled == 2 and result.failed == 0
    assert sum(h.ledgers["alpha"]._actuals.values()) == Decimal("0.160005")
    assert not allowed(h.request(request(), context()))


def test_lost_atomic_commit_response_retries_same_events_without_double_charge():
    h = host()
    h.request(request(), context())
    ledger = h.ledgers["alpha"]
    original, failures = ledger.commit_with_usage, []
    def uncertain(*args):
        result = original(*args)
        if not failures:
            failures.append(True)
            raise RuntimeError("controlled lost provider response after durable commit")
        return result
    ledger.commit_with_usage = uncertain
    assert not allowed(h.response(response(), context()))
    assert h.correlations["alpha"].get("native-request-1").status == "reserved"
    assert allowed(h.response(response(), context()))
    assert sum(ledger._actuals.values()) == Decimal("0.020005")
    assert len(ledger.events) == 2 and len(h.projections["alpha"].rows) == 4


def test_projection_failure_cannot_reopen_money_or_admit_paid_request_replay():
    h = host()
    h.request(request(), context())
    writer = h.projections["alpha"]
    original = writer.put
    def unavailable(_row):
        raise RuntimeError("controlled feed unavailable")
    writer.put = unavailable
    # Observations are written after the answer: a feed outage never withholds it (v28, gap 50).
    assert allowed(h.response(response(), context()))
    assert h.correlations["alpha"].get("native-request-1").status == "settled"
    assert h.observations.pending == [{"binding": "alpha", "request_id": "native-request-1"}]
    assert not allowed(h.request(request(), context()))
    writer.put = original
    h.observations.drain()  # the sweeper retries the queued message
    assert not h.observations.pending
    assert len(h.ledgers["alpha"].events) == 2 and len(writer.rows) == 4


def test_already_settled_response_still_requires_exact_rpc_identity():
    h = host()
    h.request(request(), context())
    assert allowed(h.response(response(), context()))
    assert not allowed(h.response(response(identifier="foreign"), context()))
    assert len(h.ledgers["alpha"].events) == 2


@pytest.mark.parametrize("kwargs", [
    {"calls": 17, "amount": "0.17"}, {"sources": 2, "amount": "0.04"},
    {"amount": "NaN"}, {"amount": "1234567"}, {"identifier": "different-rpc"},
    {"result": {"structuredContent": {"usage": {}}, "isError": True}},
])
def test_unproven_or_overbound_paid_usage_conservatively_keeps_full_reserve(kwargs):
    h = host()
    assert allowed(h.request(request(), context()))
    h.response(response(**kwargs), context())
    assert h.correlations["alpha"].get("native-request-1").status == "settled"
    assert sum(h.ledgers["alpha"]._actuals.values()) == Decimal("0.160005")
    assert not h.ledgers["alpha"].events  # no fabricated ordinary metered usage


def test_unknown_response_cannot_lookup_another_application_from_payload():
    h = host()
    assert allowed(h.request(request(), context()))
    event = response()
    event["client_id"] = "alpha"
    assert not allowed(h.response(event, context("native-missing")))
    assert all(row.status == "reserved" for row in h.ledgers["alpha"]._reservations.values())


def test_tool_catalogue_is_filtered_and_cursor_is_removed():
    h = host()
    assert allowed(h.request(request(method="tools/list"), context()))
    result = h.response(response(result={"tools": [{"name": "alpha___query"}, {"name": "beta___query"}],
                                                "nextCursor": "cross-scope-cursor"}), context())
    listing = result["mcp"]["transformedGatewayResponse"]["body"]["result"]
    assert listing == {"tools": [{"name": "alpha___query"}]}


def test_excluded_metadata_is_closed_stripped_and_never_used_as_identity():
    configuration = config()
    configuration["clients"][0]["tools"][0]["metadata_schema_by_argument"] = {
        "_context": closed({"application": {"type": "string", "maxLength": 128}})}
    h, event = host(configuration), request()
    event["mcp"]["gatewayRequest"]["body"]["params"]["arguments"]["_context"] = {"application": "application:beta"}
    result = h.request(event, context())
    assert allowed(result)
    assert result["mcp"]["transformedGatewayRequest"]["body"]["params"]["arguments"] == {
        "days": 7, "_aigp": {"user": "alpha", "client": "alpha"}}  # the verified identity, never _context
    assert h.correlations["alpha"].get("native-request-1").document["metadata"]["application_ref"] == "application:alpha"


@pytest.mark.parametrize("mutation", [
    # Control owns every budget amount: an approved configuration that carries one is refused.
    lambda c: c["clients"][0].update(budget_policy={"ref": "policy:alpha", "single_request_limit": "1"}),
    lambda c: c["clients"][1].update(ledger_table_arn=c["clients"][0]["ledger_table_arn"]),
    lambda c: c.update(shared_ledger_table_arn=c["clients"][0]["ledger_table_arn"]),
    lambda c: c.update(shared_ledger_table_arn="arn:aws:dynamodb:us-east-1:" + c["account_id"] + ":table/shared"),
    lambda c: c["clients"][0]["gateway_component"].update(unit_price_usd="NaN"),
    lambda c: c.update(issuer="https://cognito-idp.us-east-1.amazonaws.com/us-east-1_Pool1"),
    lambda c: c["clients"][0]["tools"][0]["argument_schema"].update(additionalProperties=True),
])
def test_unsafe_approved_configuration_rejected(mutation):
    c = config()
    mutation(c)
    with pytest.raises(ValueError):
        SharedGatewayConfiguration.model_validate(c)


def test_receipt_recomputes_amount_never_charges_business_total():
    component = SharedGatewayConfiguration.model_validate(config()).clients[0].tools[0].components[0]
    payload = response()["mcp"]["gatewayResponse"]["body"]["result"]["structuredContent"]
    assert actual_amount(component, payload) == Decimal("0.02")
    payload["usage"]["amount"] = "0.020001"
    with pytest.raises(ValueError):
        actual_amount(component, payload)
    with pytest.raises(ValueError):
        validate_schema({"type": "object", "$ref": "https://unapproved", "additionalProperties": False})


def test_jwt_rs256_signature_exact_issuer_access_token_client_and_scope():
    issuer = config()["issuer"]
    private = rsa.generate_private_key(public_exponent=65537, key_size=2048)
    verifier = CognitoMachineVerifier(issuer, allowed_clients={"alpha"}, jwks=SimpleNamespace(
        get_signing_key_from_jwt=lambda _token: SimpleNamespace(key=private.public_key())), now=lambda: NOW)
    claims = {"iss": issuer, "iat": int(NOW.timestamp()), "exp": int((NOW + timedelta(hours=1)).timestamp()),
              "client_id": "alpha", "token_use": "access", "scope": "aigp/invoke"}
    token = jwt.encode(claims, private, algorithm="RS256", headers={"kid": "reviewed-key"})
    assert verifier.verify({"Authorization": "Bearer " + token}) == (
        "alpha", frozenset({"aigp/invoke"}), None, "cognito:us-west-2_Pool1:alpha")  # no sub: the client is the subject
    for field, value in (("iss", "https://foreign.example"), ("token_use", "id"), ("exp", 1), ("scope", "aigp/invoke aigp/invoke"),
                         ("client_id", "foreign")):  # the audience of a Cognito access token is its client_id
        bad = jwt.encode(dict(claims, **{field: value}), private, algorithm="RS256", headers={"kid": "reviewed-key"})
        with pytest.raises(ValueError):
            verifier.verify({"authorization": "Bearer " + bad})
    other = rsa.generate_private_key(public_exponent=65537, key_size=2048)
    bad = jwt.encode(claims, other, algorithm="RS256", headers={"kid": "reviewed-key"})
    with pytest.raises(ValueError):
        verifier.verify({"authorization": "Bearer " + bad})
    with pytest.raises(ValueError):
        verifier.verify({"authorization": "Bearer " + token, "Authorization": "Bearer " + token})
    with pytest.raises(ValueError):  # no approved clients: fail closed at construction
        CognitoMachineVerifier(issuer, allowed_clients=())


def test_bound_correlation_rejects_fabricated_reservation_associations():
    delegate = InMemoryGatewayCorrelationStore()
    bound = BoundCorrelation(delegate)
    doc = {"metadata": {"components": [{"component_ref": "approved", "price_version": "v1", "maximum_amount_usd": "1"}]},
           "reservations": [{"allocation": {"contract_ref": "foreign"}, "estimate": {"rate_card_version": "v1"},
                             "amount": "1", "reservation_id": "r1"}]}
    with pytest.raises(ValueError):
        bound.put_if_absent("native", doc, ttl_seconds=100)
    assert delegate.get("native") is None


def test_native_routing_and_outbox_readers_require_exact_identity():
    from aigp_console_api.onboarding.canonical import content_digest
    row = {"request_id": "native", "configuration_digest": "digest", "status": "admitted",
           "ttl": int(NOW.timestamp()) + 1000, "client_id": "alpha", "method": "tools/call",
           "rpc_id_digest": content_digest({"id": "rpc1"}), "tool_name": "alpha___query", "started_at": NOW.isoformat()}
    storage = SimpleNamespace(get_item=lambda **_kwargs: {"Item": copy.deepcopy(row)})
    routing = DynamoDBGatewayRouting(storage, now=lambda: NOW)
    assert routing.get("native")["client_id"] == "alpha"
    with pytest.raises(ValueError):
        routing.get("different")
    row["status"] = "settled"
    with pytest.raises(ValueError):
        routing.get("native")
    reader = DynamoDBUsageReader(SimpleNamespace(get_item=lambda **_kwargs: {"Item": {
        "entity_type": "usage-outbox", "schema_version": 1, "event_id": "foreign"}}))
    with pytest.raises(ValueError):
        reader.get("approved-event")


def test_writer_uses_closed_row_and_exact_partition():
    h = host()
    h.request(request(), context())
    h.response(response(), context())
    row = next(iter(h.projections["alpha"].rows.values()))
    writes = []
    writer = DynamoDBObservationWriter(SimpleNamespace(put_item=lambda **kwargs: writes.append(kwargs)),
                                      h.clients["alpha"].projection)
    writer.put(row)
    item = writes[0]["Item"]
    assert item["pk"] == "scope:alpha" and item["sk"] == row.event_ref
    assert "document_json" not in item and item["application_ref"] == "application:alpha"
    assert item["ttl"] == int(row.observed_at.timestamp()) + 30 * 86400
    assert item["expires_at"] == row.expires_at.isoformat().replace("+00:00", "Z")
    with pytest.raises(ValueError):
        writer.put(row.model_copy(update={"application_ref": "application:beta"}))


def test_nontransactional_money_port_cannot_enter_production_host():
    h = host()
    with pytest.raises(ValueError):
        SharedGatewayHost(config(), verifier=h.verifier, routing=h.routing,
                          ledgers={"alpha": InMemoryBudgetLedger(), "beta": InMemoryBudgetLedger()},
                          correlations=h.correlations, head=h.head, overrides=h.overrides)


def test_reconciliation_schedule_is_closed_and_failed_settlement_signals_failure(monkeypatch):
    import aigp_console_api.providers.aws.shared_gateway as module
    monkeypatch.setattr(module, "configured_host", lambda: SimpleNamespace(
        reconcile=lambda **_kwargs: {"alpha": SimpleNamespace(failed=1)}))
    with pytest.raises(ValueError):
        module.reconciliation_handler({"operation": "reconcile-expired", "limit": 100, "scope": "foreign"}, None)
    with pytest.raises(RuntimeError):
        module.reconciliation_handler({"operation": "reconcile-expired", "limit": 100}, None)


def test_exact_client_rpc_alias_is_durable_before_money_and_binds_both_journals():
    from agentic_harness.shared.config.canonical import content_digest

    h, event = host(), request()
    rpc_digest = content_digest({"id": "rpc-1"})
    body_digest = content_digest(event["mcp"]["gatewayRequest"]["body"])
    alias = h.rpc_aliases["alpha"]
    reserve = h.ledgers["alpha"].reserve

    def assert_alias_first(*args, **kwargs):
        row = alias.get(rpc_digest, body_digest)
        assert row["native_request_id"] == "native-request-1"
        return reserve(*args, **kwargs)

    h.ledgers["alpha"].reserve = assert_alias_first
    assert allowed(h.request(event, context()))
    row = alias.get(rpc_digest, body_digest)
    assert row["request_id"] == client_rpc_ref("alpha", rpc_digest)
    assert row["application_ref"] == "application:alpha" and row["scope_ref"] == "scope:alpha"
    assert row["configuration_digest"] == h.client_digests["alpha"] and row["tool_name"] == "alpha___query"
    assert row["storage_retention_version"] == 1 and "ttl" not in row
    route = h.routing.get("native-request-1")
    metadata = h.correlations["alpha"].get("native-request-1").document["metadata"]
    for document in (route, metadata):
        assert document["client_rpc_ref"] == row["request_id"]
        assert document["request_body_digest"] == body_digest
        assert document["rpc_id_digest"] == rpc_digest
    assert "body" not in row and "headers" not in row and "authorization" not in row
    assert h.rpc_aliases["beta"].get(rpc_digest, body_digest) is None


def test_rpc_alias_collision_or_missing_port_never_reserves_or_dispatches():
    h = host()
    assert allowed(h.request(request(), context("native-first")))
    assert not allowed(h.request(request(), context("native-second")))
    assert h.correlations["alpha"].get("native-second") is None
    assert len(h.ledgers["alpha"]._reservations) == 2
    assert "native-second" not in h.routing.items  # refused before any routing claim
    h = host()
    del h.rpc_aliases["alpha"]
    assert not allowed(h.request(request(), context()))
    assert not h.ledgers["alpha"]._reservations
    assert h.correlations["alpha"].get("native-request-1") is None


def test_same_rpc_id_isolated_across_clients_and_changed_body_is_rejected():
    h = host()
    assert allowed(h.request(request("alpha"), context("native-alpha")))
    assert allowed(h.request(request("beta"), context("native-beta")))
    assert not set(h.rpc_aliases["alpha"].table.items) & set(h.rpc_aliases["beta"].table.items)
    changed = request()
    changed["mcp"]["gatewayRequest"]["body"]["params"]["arguments"]["days"] = 8
    assert not allowed(h.request(changed, context("native-changed")))
    assert h.correlations["alpha"].get("native-changed") is None
    assert len(h.ledgers["alpha"]._reservations) == 2


def test_alias_write_response_loss_and_exact_duplicate_preserve_single_binding():
    h = host()
    _, _, _, route, _, _, _, _ = h._request(request(), context())
    alias = h.rpc_aliases["alpha"]
    original = alias.table.put_item

    def lose_response(**kwargs):
        original(**kwargs)
        raise RuntimeError("controlled response lost after immutable write")

    alias.table.put_item = lose_response
    assert not allowed(h.request(request(), context()))
    assert not h.ledgers["alpha"]._reservations
    persisted = alias.get(route["rpc_id_digest"], route["request_body_digest"])
    assert persisted["native_request_id"] == "native-request-1"
    alias.table.put_item = original
    before = copy.deepcopy(alias.table.items)
    assert alias.claim("native-request-1", route, 900) == persisted["request_id"]
    assert alias.table.items == before
    with pytest.raises(ValueError, match="another native request"):
        alias.claim("native-different", route, 900)
    assert alias.table.items == before


@pytest.mark.parametrize("field,value", [
    ("client_id", "beta"), ("application_ref", "application:beta"),
    ("environment", "environment:foreign"), ("scope_ref", "scope:beta"),
    ("configuration_digest", "sha256:" + "0" * 64), ("native_request_id", "bad\nidentity"),
    ("method", "resources/list"), ("tool_name", "beta___query"), ("schema_version", True),
    ("schema_version", 1.0), ("method", []), ("tool_name", []),
    ("storage_retention_version", True), ("storage_retention_version", 1.0),
    ("storage_retention_version", Decimal("NaN")), ("storage_retention_version", 2),
    ("storage_retention_version", Decimal("1.5")),
    ("ttl", True), ("ttl", Decimal("NaN")), ("ttl", Decimal("0")),
    ("ttl", int(NOW.timestamp()) + 30 * 86400),
    ("ttl", Decimal("1792940928.5")), ("unexpected_body", {"sensitive": "content"}),
])
def test_alias_consistent_read_rejects_foreign_tampered_or_unclosed_records(field, value):
    h = host()
    assert allowed(h.request(request(), context()))
    alias = h.rpc_aliases["alpha"]
    row = next(iter(alias.table.items.values()))
    rpc, body = row["rpc_id_digest"], row["request_body_digest"]
    row[field] = value
    with pytest.raises(ValueError):
        alias.get(rpc, body)


def test_alias_body_digest_is_public_sdk_canonical_unicode_before_metadata_stripping():
    import json

    from agentic_harness.shared.config.canonical import content_digest, parse_finite_json

    configuration = config()
    configuration["clients"][0]["tools"][0]["metadata_schema_by_argument"] = {
        "_context": closed({"application": {"type": "string", "maxLength": 128}})}
    h, event = host(configuration), request()
    full = event["mcp"]["gatewayRequest"]["body"]
    full["id"] = "请求-λ"
    full["params"]["arguments"]["_context"] = {"application": "应用"}
    wire = json.dumps(full, separators=(",", ":"), ensure_ascii=False).encode()
    expected_body = content_digest(parse_finite_json(wire))
    expected_rpc = content_digest({"id": full["id"]})
    assert allowed(h.request(event, context()))
    row = h.rpc_aliases["alpha"].get(expected_rpc, expected_body)
    assert row["request_body_digest"] == expected_body
    assert "_context" not in h.routing.items["native-request-1"]
    canonical = h._request(event, context())[4]["mcp"]["gatewayRequest"]["body"]
    assert content_digest(canonical) != expected_body


def test_old_native_routing_response_remains_compatible_without_backfilled_linkage():
    from aigp_console_api.onboarding.canonical import content_digest

    h = host()
    assert allowed(h.request(request(), context()))
    for field in ("client_rpc_ref", "request_body_digest"):
        h.routing.items["native-request-1"].pop(field)
        h.correlations["alpha"].get("native-request-1").document["metadata"].pop(field)
    assert allowed(h.response(response(), context()))
    row = {"request_id": "native", "configuration_digest": version(h, "alpha"), "status": "admitted",
           "ttl": int(NOW.timestamp()) + 1000, "client_id": "alpha", "method": "tools/call",
           "rpc_id_digest": content_digest({"id": "rpc-1"}), "tool_name": "alpha___query",
           "started_at": NOW.isoformat()}
    storage = SimpleNamespace(get_item=lambda **_kwargs: {"Item": copy.deepcopy(row)})
    routing = DynamoDBGatewayRouting(storage, now=lambda: NOW)
    assert "client_rpc_ref" not in routing.get("native")
    row["client_rpc_ref"] = client_rpc_ref("alpha", row["rpc_id_digest"])
    with pytest.raises(ValueError, match="incomplete"):
        routing.get("native")
    row["request_body_digest"] = content_digest({"opaque": "request"})
    assert routing.get("native")["client_rpc_ref"] == row["client_rpc_ref"]
    row["client_rpc_ref"] = client_rpc_ref("beta", row["rpc_id_digest"])
    with pytest.raises(ValueError, match="conflicting"):
        routing.get("native")


def test_alias_native_decimal_numbers_are_valid_and_unsafe_key_inputs_are_rejected():
    from agentic_harness.shared.config.canonical import content_digest

    h = host()
    assert allowed(h.request(request(), context()))
    alias = h.rpc_aliases["alpha"]
    row = next(iter(alias.table.items.values()))
    row["schema_version"] = Decimal("1")
    row["storage_retention_version"] = Decimal("1")
    assert alias.get(row["rpc_id_digest"], row["request_body_digest"])["native_request_id"] == "native-request-1"
    for client in ("", "alpha\0beta", "alpha\n", "a" * 129):
        with pytest.raises(ValueError):
            client_rpc_ref(client, content_digest({"id": "rpc-1"}))
    for digest in ("sha256:" + "X" * 64, "sha256:" + "0" * 63, None):
        with pytest.raises(ValueError):
            client_rpc_ref("alpha", digest)
    for ttl in (True, 0, 59, 3601):
        _, _, _, route, _, _, _, _ = h._request(request(), context())
        with pytest.raises(ValueError):
            alias.claim("native-request-1", route, ttl)


def test_permanent_alias_survives_old_deletion_horizon_and_never_binds_another_request():
    h = host()
    assert allowed(h.request(request(), context()))
    alias = h.rpc_aliases["alpha"]
    _, _, _, route, _, _, _, _ = h._request(request(), context())
    original = copy.deepcopy(alias.table.items)
    alias.now = lambda: NOW + timedelta(days=365)
    row = alias.get(route["rpc_id_digest"], route["request_body_digest"])
    assert row["storage_retention_version"] == 1 and "ttl" not in row
    assert alias.claim("native-request-1", route, 900) == row["request_id"]
    with pytest.raises(ValueError, match="another native request"):
        alias.claim("native-replay", route, 900)
    assert alias.table.items == original
    assert not allowed(h.request(request(), context("native-replay")))
    assert len(h.ledgers["alpha"]._reservations) == 2
    assert h.correlations["alpha"].get("native-replay") is None


def test_legacy_alias_reads_and_duplicate_claims_preserve_original_ttl_without_migration():
    h = host()
    assert allowed(h.request(request(), context()))
    alias = h.rpc_aliases["alpha"]
    row = next(iter(alias.table.items.values()))
    row.pop("storage_retention_version")
    row["ttl"] = Decimal(int(NOW.timestamp()) + 86400 + 900)
    _, _, _, route, _, _, _, _ = h._request(request(), context())
    original = copy.deepcopy(alias.table.items)
    assert alias.get(route["rpc_id_digest"], route["request_body_digest"]) == row
    assert alias.claim("native-request-1", route, 900) == row["request_id"]
    assert alias.table.items == original
    alias.now = lambda: NOW + timedelta(days=2)
    with pytest.raises(ValueError, match="expired"):
        alias.get(route["rpc_id_digest"], route["request_body_digest"])
    assert alias.table.items == original


@pytest.mark.parametrize("ttl", [True, Decimal("NaN"), Decimal("1.5"), 0,
                                int(NOW.timestamp()) + 30 * 86400])
def test_legacy_alias_retention_bounds_remain_strict(ttl):
    h = host()
    assert allowed(h.request(request(), context()))
    alias = h.rpc_aliases["alpha"]
    row = next(iter(alias.table.items.values()))
    row.pop("storage_retention_version")
    row["ttl"] = ttl
    with pytest.raises(ValueError):
        alias.get(row["rpc_id_digest"], row["request_body_digest"])


def test_permanent_native_route_survives_timeout_and_never_reopens_claim():
    storage = AliasTable()
    clock = {"now": NOW}
    routing = DynamoDBGatewayRouting(storage, now=lambda: clock["now"])
    route = {"client_id": "alpha", "method": "ping", "rpc_id_digest": "digest",
             "tool_name": "", "started_at": NOW.isoformat(), "configuration_digest": "sha256:" + "a" * 64}
    assert routing.claim("native", route, 900)
    storage.items["native"]["status"] = "admitted"
    original = copy.deepcopy(storage.items)
    clock["now"] += timedelta(days=365)
    assert routing.get("native")["storage_retention_version"] == 1
    assert "ttl" not in routing.get("native")
    assert routing.claim("native", route, 900) is False
    assert storage.items == original


@pytest.mark.parametrize("version", [True, 1.0, 0, 2, Decimal("NaN"), Decimal("1.5")])
def test_native_route_rejects_unknown_durable_storage_version(version):
    row = {"request_id": "native", "configuration_digest": "digest", "status": "admitted",
           "storage_retention_version": version, "client_id": "alpha", "method": "ping",
           "rpc_id_digest": "digest", "tool_name": "", "started_at": NOW.isoformat()}
    storage = SimpleNamespace(get_item=lambda **_kwargs: {"Item": row})
    with pytest.raises(ValueError):
        DynamoDBGatewayRouting(storage, now=lambda: NOW).get("native")


def test_durable_route_cannot_mix_ttl_or_accept_request_selected_storage_policy():
    storage = AliasTable()
    routing = DynamoDBGatewayRouting(storage, now=lambda: NOW)
    route = {"client_id": "alpha", "method": "ping", "rpc_id_digest": "digest",
             "tool_name": "", "started_at": NOW.isoformat(), "configuration_digest": "sha256:" + "a" * 64}
    for field, value in (("ttl", int(NOW.timestamp()) + 1), ("storage_retention_version", 1)):
        with pytest.raises(ValueError, match="storage policy"):
            routing.claim("native", {**route, field: value}, 900)
    assert not storage.items
    assert routing.claim("native", route, 900)
    storage.items["native"].update(status="admitted", ttl=int(NOW.timestamp()) + 100)
    with pytest.raises(ValueError):
        routing.get("native")


def test_configured_native_factory_installs_scoped_aliases_without_new_tables(monkeypatch):
    import boto3

    import aigp_console_api.providers.aws.platform_onboarding as platform
    import aigp_console_api.providers.aws.shared_gateway as module

    approved = SharedGatewayConfiguration.model_validate(agent_config())
    tables, names = {}, []

    def table_for(name):
        names.append(name)
        if name not in tables:
            tables[name] = AliasTable()
            tables[name].meta = SimpleNamespace(client=SimpleNamespace())
        return tables[name]

    resource = SimpleNamespace(Table=table_for)
    pins = []
    pin_1, pin_2 = (platform.ConfigurationReference("b", f"k{n}", "v", "d", REGION) for n in (1, 2))
    monkeypatch.setattr(platform, "configured_reference", lambda: pin_1)
    monkeypatch.setattr(platform, "load_configuration", lambda reference: pins.append(reference) or SimpleNamespace(
        shared_gateway=approved, consumer_observation_retention_seconds=30 * 86400))
    monkeypatch.setenv("AWS_REGION", REGION)
    for name in ("APPCONFIG_APPLICATION", "HEAD_ENVIRONMENT", "HEAD_PROFILE",
                 "OVERRIDES_ENVIRONMENT", "OVERRIDES_PROFILE"):
        monkeypatch.setenv("AIGP_GATEWAY_" + name, "abc1234")
    monkeypatch.setattr(boto3, "resource", lambda *_args, **_kwargs: resource)
    monkeypatch.setattr(boto3, "client", lambda service, **_kwargs: (
        SimpleNamespace(get_caller_identity=lambda: {"Account": ACCOUNT}) if service == "sts"
        else SimpleNamespace()))
    module._host.cache_clear()
    module._readers.cache_clear()
    try:
        native = module.configured_host()
        assert set(native.rpc_aliases) == {"alpha", "beta"}
        # #290: the machine-token verifier admits each binding client and its agent's own Gateway client.
        assert native.verifier.allowed_clients == {"alpha", "alphaagent", "beta"}
        for name in ("alpha", "beta"):
            assert native.rpc_aliases[name].table is tables[name + "-correlation"]
            assert native.rpc_aliases[name].client.client_id == name
            assert native.rpc_aliases[name].digest == native.client_digests[name]
        assert set(names) == {"routing", "alpha-ledger", "beta-ledger",
                             "alpha-correlation", "beta-correlation",
                             "alpha-projection", "beta-projection"}
        # DR24 A1: the host is built once per pin read at run time; a new pin builds it again.
        # DR24 A5: the head here is unreadable (stale), so the pin profile is the fallback.
        assert module.configured_host() is native and pins == [pin_1] and native.pin == ("k1", "v", "d")
        monkeypatch.setattr(platform, "configured_reference", lambda: pin_2)
        assert module.configured_host() is not native and pins == [pin_1, pin_2]
    finally:
        module._host.cache_clear()
        module._readers.cache_clear()


HEAD_PIN = HeadPin(key="approved-platform/onboarding/" + "a" * 64 + ".json", version="v1", sha256="a" * 64)


def test_one_head_read_gives_the_pin_and_its_versions_and_an_old_head_falls_back_to_the_pin_profile(monkeypatch):
    """DR24 A5: a v2 head names the pin its versions were computed from, so the host loads exactly that configuration
    (no separate pin profile read); a v1 head (no pin) still works for one roll through the pin profile (A1)."""
    import aigp_console_api.providers.aws.platform_onboarding as platform
    import aigp_console_api.providers.aws.shared_gateway as module

    monkeypatch.setenv("AIGP_CONSOLE_MANIFEST_BUCKET", "manifests")
    monkeypatch.setattr(platform, "pinned_values", lambda _env: pytest.fail("a v2 head must not read the pin profile"))
    v2 = head_for(SharedGatewayConfiguration.model_validate(config())).model_copy(update={
        "schema_version": "aigp.gateway-head.v2", "approved_configuration": HEAD_PIN})
    reference = module.head_pinned_reference(Static(GatewayHead.model_validate(v2.model_dump(mode="json"))))
    assert (reference.bucket, reference.key, reference.version, reference.digest) == (
        "manifests", HEAD_PIN.key, "v1", "a" * 64)
    profile = SimpleNamespace(key="from-profile")
    monkeypatch.setattr(platform, "configured_reference", lambda: profile)
    assert module.head_pinned_reference(Static(head_for(SharedGatewayConfiguration.model_validate(config())))) is profile
    with pytest.raises(ValueError, match="v2 Gateway head carries"):  # strict: a pin needs v2, v2 needs a pin
        GatewayHead.model_validate({**v2.model_dump(mode="json"), "schema_version": "aigp.gateway-head.v1"})
    with pytest.raises(ValueError, match="v2 Gateway head carries"):
        GatewayHead.model_validate({**v2.model_dump(mode="json"), "approved_configuration": None})


def test_a_head_whose_pin_differs_from_the_hosts_configuration_fails_closed():
    """DR24 A5: the host was built from pin P; a head naming another pin is refused 503 (never admitted under the
    wrong versions); the same pin admits."""
    h = host()
    pinned = h.head.document.model_copy(update={"schema_version": "aigp.gateway-head.v2",
                                                "approved_configuration": HEAD_PIN})
    h.head.document = GatewayHead.model_validate(pinned.model_dump(mode="json"))
    h.pin = ("approved-platform/onboarding/" + "b" * 64 + ".json", "v1", "b" * 64)
    status, error = refusal(h.request(request(), context()))
    assert (status, error["message"]) == (503, "CONTROL_BUNDLE_INVALID") and no_money(h)
    h.pin = (HEAD_PIN.key, HEAD_PIN.version, HEAD_PIN.sha256)
    assert allowed(h.request(request(), context("native-request-2")))


# --- EXE-2 PR A: governed request admission -------------------------------

ROOT = Path(__file__).resolve().parents[4]
FIXTURES = Path(__file__).parent / "fixtures" / "mcp"
TRACE = "00-4bf92f3577b34da6a3ce929d0e0e4736-00f067aa0ba902b7-01"


def fixture(name):
    """Load a recorded interceptor event fixture."""
    event = json.loads((FIXTURES / name).read_text())
    event.pop("_provenance")
    return event


def refusal(output):
    """The JSON-RPC error the interceptor returned instead of the request."""
    response = output["mcp"]["transformedGatewayResponse"]
    return response["statusCode"], response["body"]["error"]


def no_money(h):
    """Whether no route was claimed and no budget reserved."""
    return h.routing.items == {} and all(not ledger._reservations for ledger in h.ledgers.values())


def pause(scope="scope:alpha", target="*", minutes=10):
    """A pause override on a scope and target that expires after the given minutes."""
    return TargetAvailabilityOverride(
        override_ref="override:1", target_ref=target, routing_scope=scope, action="disable",
        reason_code="pause", expires_at=NOW + timedelta(minutes=minutes), version=1,
        requested_by_ref="persona:executor", authorization_decision_ref="decision:1",
        created_at=NOW - timedelta(minutes=1))


def test_a_pause_in_the_overrides_document_is_left_to_the_cedar_forbid():
    """DR18: pause, revoke and route disable are Cedar forbids on the policy engine; the interceptor no longer reads
    them (it still reads the budget caps)."""
    h = host()
    h.overrides.document = GatewayOverrides(overrides=(pause(), pause(target="alpha___query")))
    assert allowed(h.request(request(), context()))


def test_digest_mismatch_refused_and_pointer_lag_passes_once_head_catches_up():
    h = host()
    stale = GatewayHead(enforced=ENFORCED, clients={"alpha": ClientControl(binding="verified", versions=("sha256:" + "1" * 64,)),
                                 "beta": h.head.document.clients["beta"]})
    h.head.document = stale
    status, error = refusal(h.request(request(), context()))
    assert (status, error["message"]) == (409, "CONTROL_BUNDLE_INVALID") and no_money(h)
    h.head.document = head_for(h.configuration)
    assert allowed(h.request(request(), context()))


@pytest.mark.parametrize("head", ["quarantined", "missing"])
def test_client_whose_binding_is_not_verified_is_refused(head):
    h = host()
    document = head_for(h.configuration, alpha="quarantined")
    if head == "missing":
        document = GatewayHead(enforced=ENFORCED, clients={"beta": document.clients["beta"]})
    h.head.document = document
    assert refusal(h.request(request(), context()))[1]["message"] == "BINDING_QUARANTINED" and no_money(h)


def test_stale_control_state_fails_closed_before_money():
    h = host()
    h.overrides.document = OverridesStale("old")
    status, error = refusal(h.request(request(), context()))
    assert (status, error["message"]) == (503, "CONTROL_BUNDLE_INVALID") and no_money(h)


def test_onboarding_a_second_client_does_not_fail_the_first_clients_in_flight_response():
    one = config()
    one["clients"] = one["clients"][:1]
    before = host(one)
    assert allowed(before.request(request(), context()))
    after = host()
    assert version(after, "alpha") == version(before, "alpha")
    after.routing, after.correlations["alpha"] = before.routing, before.correlations["alpha"]
    after.ledgers["alpha"], after.usage_readers["alpha"] = before.ledgers["alpha"], before.usage_readers["alpha"]
    assert allowed(after.response(response(), context()))
    assert after.correlations["alpha"].get("native-request-1").status == "settled"


def test_row_under_previous_version_settles_and_older_version_is_refused():
    before = host()
    assert allowed(before.request(request(), context()))
    changed = config()
    changed["clients"][0]["release_ref"] = "release:2"
    after = host(changed)
    after.routing, after.correlations["alpha"] = before.routing, before.correlations["alpha"]
    after.ledgers["alpha"] = before.ledgers["alpha"]
    previous = version(before, "alpha")
    after.head.document = GatewayHead(enforced=ENFORCED, clients={**after.head.document.clients, "alpha": ClientControl(
        binding="verified", versions=(version(after, "alpha"), previous))})
    native = response()
    output = after.response(native, context())
    assert output["mcp"]["transformedGatewayResponse"] == native["mcp"]["gatewayResponse"]
    # N-1 cannot be priced by this host: it keeps the full conservative hold (F5.5).
    assert sum(after.ledgers["alpha"]._actuals.values()) == Decimal("0.160005")
    # N-2: a response under a retired version is refused with a typed code.
    retired = host()
    assert allowed(retired.request(request(), context("native-old")))
    retired.routing.items["native-old"]["configuration_digest"] = "sha256:" + "2" * 64
    status, error = refusal(retired.response(response(), context("native-old")))
    assert (status, error["message"]) == (409, "CONTROL_BUNDLE_INVALID")


def test_mcp_fixture_round_trip_passthrough_is_byte_for_byte():
    h = host()
    event = fixture("tools-call-request.json")
    output = h.request(copy.deepcopy(event), context())
    forwarded = copy.deepcopy(event["mcp"]["gatewayRequest"]["body"])
    forwarded["params"]["arguments"]["_aigp"] = output["mcp"]["transformedGatewayRequest"]["body"]["params"][
        "arguments"]["_aigp"]  # DR18: a Lambda tool's identity envelope; the caller's arguments byte for byte
    assert output["mcp"] == {"transformedGatewayRequest": {"body": forwarded}}
    native = fixture("tools-call-response.json")
    output = h.response(copy.deepcopy(native), context())
    assert json.dumps(output["mcp"]["transformedGatewayResponse"], sort_keys=True) == json.dumps(
        native["mcp"]["gatewayResponse"], sort_keys=True)


@pytest.mark.parametrize("name", ["jsonrpc-error-response.json", "gateway-5xx-response.json"])
def test_native_error_after_dispatch_passes_through_and_settles_full_hold_unknown(name):
    h = host()
    assert allowed(h.request(fixture("tools-call-request.json"), context()))
    native = fixture(name)
    output = h.response(copy.deepcopy(native), context())
    # A deny still runs every response handler, and the native bytes are never rewritten.
    assert output["mcp"]["transformedGatewayResponse"] == native["mcp"]["gatewayResponse"]
    assert "SETTLEMENT_UNAVAILABLE" not in json.dumps(output)
    assert h.correlations["alpha"].get("native-request-1").status == "settled"
    assert sum(h.ledgers["alpha"]._actuals.values()) == Decimal("0.160005")
    assert h.routing.items["native-request-1"]["outcome"] == "outcome_unknown"


def test_error_before_dispatch_releases_the_holds():
    h = host()
    original = h.routing.admitted

    def lost(*_args):
        raise RuntimeError("controlled admission write failure")
    h.routing.admitted = lost
    assert refusal(h.request(request(), context()))[1]["message"] == "ADMISSION_DENIED"
    h.routing.admitted = original
    native = fixture("jsonrpc-error-response.json")
    assert h.response(native, context())["mcp"]["transformedGatewayResponse"] == native["mcp"]["gatewayResponse"]
    assert all(row.status == "released" for row in h.ledgers["alpha"]._reservations.values())
    assert sum(h.ledgers["alpha"]._actuals.values()) == 0


def test_response_without_any_aigp_claim_passes_native_error_unchanged():
    h = host()
    native = fixture("gateway-5xx-response.json")
    assert h.response(native, context("never-admitted"))["mcp"]["transformedGatewayResponse"] == \
        native["mcp"]["gatewayResponse"]
    assert h.response(native, SimpleNamespace())["mcp"]["transformedGatewayResponse"] == \
        native["mcp"]["gatewayResponse"]


def test_aigp_refusal_carries_request_id_traceparent_reason_and_docs_link():
    h = host()
    h.head.document = head_for(h.configuration, alpha="quarantined")
    event = request()
    event["mcp"]["gatewayRequest"]["headers"]["traceparent"] = TRACE
    data = refusal(h.request(event, context()))[1]["data"]
    assert data == {"reason": REFUSAL_CATALOGUE["BINDING_QUARANTINED"].reason,
                    "docs_link": REFUSAL_CATALOGUE["BINDING_QUARANTINED"].docs_link,
                    "request_id": "native-request-1", "traceparent": TRACE}


@pytest.mark.parametrize("value", ["garbage", "00-" + "0" * 32 + "-00f067aa0ba902b7-01",
                                   TRACE.upper(), "ff" + TRACE[2:]])
def test_invalid_traceparent_is_dropped_not_denied(value):
    h = host()
    event = request()
    event["mcp"]["gatewayRequest"]["headers"]["traceparent"] = value
    assert allowed(h.request(event, context()))
    assert "traceparent" not in h.routing.items["native-request-1"]
    h, valid = host(), request()
    valid["mcp"]["gatewayRequest"]["headers"]["traceparent"] = TRACE
    assert allowed(h.request(valid, context()))
    assert h.routing.items["native-request-1"]["traceparent"] == TRACE
    assert h.routing.items["native-request-1"]["spoke_ref"] == "spoke:alpha"


def test_forged_session_or_journey_header_does_not_move_a_hold():
    plain, forged = host(), host()
    plain.request(request(), context())
    event = request()
    event["mcp"]["gatewayRequest"]["headers"].update({
        "x-aigp-journey-ref": "journey:other", "x-aigp-session": "runtime-session:" + "f" * 40})
    forged.request(event, context())
    allocations = [sorted((row.allocation.model_dump_json(), str(row.amount))
                          for row in h.ledgers["alpha"]._reservations.values()) for h in (plain, forged)]
    assert allocations[0] == allocations[1]


def test_override_store_has_no_physical_ttl():
    for model in (GatewayOverrides, GatewayHead, ClientControl, TargetAvailabilityOverride):
        assert not {"ttl", "TimeToLiveSpecification"} & set(model.model_fields)
    assert "TimeToLiveSpecification" not in (ROOT / "apps/console/infra/templates/shared-interceptors.yaml").read_text()


@shaped("appconfigdata")
class FakeAppConfig:
    """Fake AppConfig Data client returning documents in order; can fail."""
    def __init__(self, *documents):
        self.documents, self.polls, self.fail = list(documents), 0, False

    def start_configuration_session(self, **kwargs):
        """Check the poll interval and start a session."""
        assert kwargs["RequiredMinimumPollIntervalInSeconds"] >= 15  # the AppConfig Data minimum
        return {"InitialConfigurationToken": "token-0"}

    def get_latest_configuration(self, *, ConfigurationToken):
        """Return the next document, or raise the configured failure."""
        if self.fail:
            raise ClientError({"Error": {"Code": "InternalServerException"}}, "GetLatestConfiguration")
        self.polls += 1
        raw = self.documents.pop(0) if self.documents else b""
        return {"Configuration": io.BytesIO(raw), "NextPollConfigurationToken": f"token-{self.polls}"}


class MovingClock:
    """Clock the test can advance."""
    def __init__(self):
        self.clock = FixedClock(NOW)

    def now(self):
        """Return the current time."""
        return self.clock.now()

    def advance(self, seconds):
        """Advance the clock by the given seconds."""
        self.clock = self.clock.advanced(timedelta(seconds=seconds))


def alarm_threshold():
    """The override poll-age alarm threshold from shared-interceptors.yaml."""
    loader = type("Loader", (yaml.SafeLoader,), {})
    loader.add_multi_constructor("!", lambda _loader, _suffix, node: None)
    template = yaml.load((ROOT / "apps/console/infra/templates/shared-interceptors.yaml").read_text(), Loader=loader)
    return template["Resources"]["OverridePollAgeAlarm"]["Properties"]["Threshold"]


def test_override_staleness_bound_refetch_alarm_and_bad_document():
    clock, client = MovingClock(), FakeAppConfig(GatewayOverrides().model_dump_json().encode())
    reader = AppConfigDocumentReader(client, GatewayOverrides, application="app1", environment="env1",
                                     profile="prof1", clock=clock)
    assert reader.current() == GatewayOverrides()
    clock.advance(STALENESS_BOUND_SECONDS + 1)  # a cached document past its bound is re-fetched, not trusted
    assert reader.current() == GatewayOverrides() and client.polls == 2
    client.fail = True
    clock.advance(alarm_threshold() + 1)
    reader.current()  # still allowed ...
    assert reader.poll_age_seconds() > alarm_threshold()  # ... but the alarm already fires
    clock.advance(STALENESS_BOUND_SECONDS - alarm_threshold())
    with pytest.raises(OverridesStale):
        reader.current()
    client.fail = False
    client.documents.append(b'{"schema_version": "aigp.gateway-overrides.v1", "overrides": [{"forged": 1}]}')
    clock.advance(POLL_SECONDS + 1)
    with pytest.raises(OverridesStale):  # a deployed document that fails validation is refused
        reader.current()
    clock.advance(POLL_SECONDS + 1)  # unchanged polls keep refusing until a valid document arrives
    with pytest.raises(OverridesStale):
        reader.current()


def test_update_gateway_round_trip_keeps_every_field_and_moves_both_functions():
    old = "arn:aws:lambda:us-west-2:123456789012:function:aigp-np-request:1"
    current = {name: {"field": name} for name in UPDATE_GATEWAY_FIELDS}
    current.update(gatewayId="gw-1", gatewayArn=GATEWAY, status="READY", interceptorConfigurations=[
        {"interceptor": {"lambda": {"arn": old}}, "interceptionPoints": ["REQUEST"],
         "inputConfiguration": {"passRequestHeaders": True}},
        {"interceptor": {"lambda": {"arn": old.replace("request", "response")}}, "interceptionPoints": ["RESPONSE"]}])
    request_arn, response_arn = old.replace(":1", ":2"), old.replace("request:1", "response:2")
    plan = interceptor_update_request(current, request_arn=request_arn, response_arn=response_arn)
    assert set(plan) == {"gatewayIdentifier", *UPDATE_GATEWAY_FIELDS}
    assert all(plan[name] == current[name] for name in UPDATE_GATEWAY_FIELDS if name != "interceptorConfigurations")
    assert [row["interceptor"]["lambda"]["arn"] for row in plan["interceptorConfigurations"]] == [
        request_arn, response_arn]
    assert plan["interceptorConfigurations"][0]["inputConfiguration"] == {"passRequestHeaders": True}
    with pytest.raises(ValueError, match="together"):
        interceptor_update_request(current, request_arn=request_arn, response_arn=old.replace("request", "response"))


def test_interceptor_env_table_matches_template():
    loader = type("Loader", (yaml.SafeLoader,), {})
    loader.add_multi_constructor("!", lambda _loader, suffix, node: {suffix: _loader.construct_scalar(node)})
    template = yaml.load((ROOT / "apps/console/infra/templates/shared-interceptors.yaml").read_text(), Loader=loader)
    actual = {(name, variable, value["Ref"])
              for name, resource in template["Resources"].items() if resource["Type"] == "AWS::Lambda::Function"
              for variable, value in resource["Properties"]["Environment"]["Variables"].items()
              if variable != "AIGP_CONSOLE_AUTH_MODE"}  # S4: the literal oidc every Console function sets (check_cfn A1)
    table = (ROOT / "docs/gateway-interceptor-environment.md").read_text()
    documented = {(fn, var, param) for fn, var, param, secret in re.findall(
        r"^\| (\w+Function) \| `(\w+)` \| `(\w+)` \| (no|yes) \|$", table, flags=re.M) if secret == "no"}
    assert documented == actual


# --- EXE-2 PR B: Guardrail step, route disable and revoke, after-answer observations ---

@shaped("bedrock-runtime")
class FakeGuardrails:
    """Fake Bedrock Guardrails client that blocks the given texts."""
    def __init__(self, blocked=()):
        self.blocked, self.calls = set(blocked), []

    def apply_guardrail(self, **kwargs):
        """Record the call and intervene when the source is blocked."""
        self.calls.append(kwargs)
        return {"action": "GUARDRAIL_INTERVENED" if kwargs["source"] in self.blocked else "NONE"}


def model_host(*, guardrails=True, blocked=(), client=True):
    """A host with an HTTP model route, with or without guardrails."""
    configuration = config()
    configuration["clients"][0]["tools"][0]["route_kind"] = "model"
    h = host(configuration)
    if guardrails:
        refs = (GuardrailRef(guardrail_identifier="gr-hub", version="3"),)
        h.head.document = GatewayHead(enforced=ENFORCED, clients={**h.head.document.clients, "alpha": h.head.document.clients[
            "alpha"].model_copy(update={"guardrails": refs})})
    h.guardrail_client = FakeGuardrails(blocked) if client else None
    return h


def test_guardrail_flag_off_is_a_no_op_on_the_model_route():
    h = model_host(guardrails=False, client=False)
    assert allowed(h.request(request(), context()))
    assert allowed(h.response(response(), context()))


def test_guardrail_runs_first_on_input_and_on_output_with_the_bundle_version():
    h = model_host()
    assert allowed(h.request(request(), context()))
    assert allowed(h.response(response(), context()))
    assert [(c["source"], c["guardrailIdentifier"], c["guardrailVersion"]) for c in h.guardrail_client.calls] == [
        ("INPUT", "gr-hub", "3"), ("OUTPUT", "gr-hub", "3")]
    tool_only = host()  # a non-model route never calls ApplyGuardrail
    tool_only.guardrail_client = FakeGuardrails()
    assert allowed(tool_only.request(request(), context())) and not tool_only.guardrail_client.calls


def test_guardrail_block_on_input_refuses_before_money():
    h = model_host(blocked={"INPUT"})
    status, error = refusal(h.request(request(), context()))
    assert (status, error["message"]) == (403, "GUARDRAIL_BLOCKED") and no_money(h)


def test_guardrail_block_on_output_withholds_answer_after_settlement():
    h = model_host(blocked={"OUTPUT"})
    assert allowed(h.request(request(), context()))
    status, error = refusal(h.response(response(), context()))
    assert (status, error["message"]) == (403, "GUARDRAIL_BLOCKED")
    assert h.correlations["alpha"].get("native-request-1").status == "settled"  # the model ran; money settles


def test_guardrails_on_with_none_defined_refuse_the_model_route():
    h = model_host(guardrails=False)
    h.head.document = GatewayHead(enforced=h.head.document.enforced, clients={**h.head.document.clients, "alpha": h.head.document.clients[
        "alpha"].model_copy(update={"guardrails_required": True})})
    assert refusal(h.request(request(), context()))[1]["message"] == "CONTROL_BUNDLE_INVALID" and no_money(h)


def test_guardrail_enabled_route_without_its_client_fails_closed():
    h = model_host(client=False)
    assert refusal(h.request(request(), context()))[1]["message"] == "ADMISSION_DENIED" and no_money(h)


def test_observations_are_written_after_the_answer_by_the_sweeper(monkeypatch):
    import aigp_console_api.providers.aws.shared_gateway as module
    h = host()
    sent = []
    h.observations = sent.append
    assert allowed(h.request(request(), context())) and allowed(h.response(response(), context()))
    assert not h.projections["alpha"].rows and sent == [{"binding": "alpha", "request_id": "native-request-1"}]
    monkeypatch.setattr(module, "configured_host", lambda: h)
    batch = {"Records": [{"messageId": "m1", "body": json.dumps(sent[0])},
                         {"messageId": "m2", "body": json.dumps({"client_id": "alpha", "request_id": "unknown"})},
                         {"messageId": "m3", "body": json.dumps({**sent[0], "extra": 1})}]}
    assert module.observation_handler(batch, None) == {"batchItemFailures": [
        {"itemIdentifier": "m2"}, {"itemIdentifier": "m3"}]}
    assert len(h.projections["alpha"].rows) == 4
    assert module.observation_handler({"Records": batch["Records"][:1]}, None) == {"batchItemFailures": []}
    assert len(h.projections["alpha"].rows) == 4  # idempotent replay
    with pytest.raises(ValueError):
        module.observation_handler({"Records": []}, None)


def test_lost_observation_message_is_kept_by_the_outbox_and_swept_on_schedule(monkeypatch):
    import aigp_console_api.providers.aws.shared_gateway as module

    h = host()

    def lost(_message):
        raise RuntimeError("SQS send failed")

    h.observations = lost
    # The answer is not blocked: settlement and its outbox row are durable before it.
    assert allowed(h.request(request(), context())) and allowed(h.response(response(), context()))
    assert h.correlations["alpha"].get("native-request-1").status == "settled"
    assert h.correlations["alpha"].outbox == {"native-request-1": "pending"} and not h.projections["alpha"].rows
    monkeypatch.setattr(module, "configured_host", lambda: h)
    sweep = {"operation": "sweep-observation-outbox", "limit": 100}
    assert module.observation_handler(sweep, None) == {"swept": 1, "failed": 0}
    assert len(h.projections["alpha"].rows) == 4 and h.correlations["alpha"].outbox == {"native-request-1": "observed"}
    assert module.observation_handler(sweep, None) == {"swept": 0, "failed": 0}
    # A late SQS delivery after the sweep is an idempotent replay.
    h.observe({"client_id": "alpha", "request_id": "native-request-1"})
    assert len(h.projections["alpha"].rows) == 4
    for bad in ({**sweep, "limit": 1000}, {"operation": "reconcile-expired", "limit": 100}):
        with pytest.raises(ValueError):
            module.observation_handler(bad, None)


def test_a_row_that_cannot_be_projected_stays_pending_and_the_sweep_fails_visibly(monkeypatch):
    import aigp_console_api.providers.aws.shared_gateway as module

    h = host()
    h.correlations["alpha"].outbox["native-unknown"] = "pending"  # no settled request behind it
    monkeypatch.setattr(module, "configured_host", lambda: h)
    with pytest.raises(RuntimeError, match="still pending"):
        module.observation_handler({"operation": "sweep-observation-outbox", "limit": 100}, None)
    assert h.correlations["alpha"].outbox == {"native-unknown": "pending"}


def test_projected_clients_require_the_durable_observation_outbox():
    h = host()
    plain = {name: InMemoryGatewayCorrelationStore() for name in h.clients}
    with pytest.raises(ValueError, match="observation outbox"):
        SharedGatewayHost(h.configuration, verifier=h.verifier, routing=h.routing, ledgers=h.ledgers,
                          correlations=plain, head=h.head, overrides=h.overrides, projections=h.projections,
                          observations=h.observations)


class TransactionTable:
    """DynamoDB stand-in for the outbox store: one atomic transaction over the correlation table."""

    def __init__(self):
        from botocore.exceptions import ClientError as Error

        self.items, self.name = {}, "alpha-correlation"
        client = SimpleNamespace(exceptions=SimpleNamespace(ConditionalCheckFailedException=Error))
        client.transact_write_items = self.transact
        self.meta = SimpleNamespace(client=client)
        self.fail = False

    def transact(self, *, TransactItems):
        """Apply the update and put of one transaction, honouring their conditions."""
        update, put = TransactItems[0]["Update"], TransactItems[1]["Put"]
        assert update["TableName"] == put["TableName"] == self.name
        record = self.items.get(update["Key"]["request_id"], {})
        values = update["ExpressionAttributeValues"]
        if self.fail or record.get("status") != "settling" or record.get("lease_token") != values[":lease_token"] \
                or put["Item"]["request_id"] in self.items:
            raise ClientError({"Error": {"Code": "TransactionCanceledException"}}, "TransactWriteItems")
        record.update(status="settled", outcome=values[":outcome"], settled_at=values[":now"])
        record.pop("lease_token")
        self.items[put["Item"]["request_id"]] = copy.deepcopy(put["Item"])

    def get_item(self, *, Key, ConsistentRead):
        """Return the request item, if any."""
        item = self.items.get(Key["request_id"])
        return {} if item is None else {"Item": copy.deepcopy(item)}

    def query(self, *, IndexName, KeyConditionExpression, ExpressionAttributeNames, ExpressionAttributeValues, Limit):
        """Query the pending-expiry index."""
        assert IndexName == "pending-expiry"
        return {"Items": [copy.deepcopy(item) for item in self.items.values()
                          if item.get("status") == ExpressionAttributeValues[":pending"]
                          and item.get("expires_at_epoch", 1 << 62) <= ExpressionAttributeValues[":now"]][:Limit]}

    def update_item(self, *, Key, ConditionExpression, ExpressionAttributeValues, **_kwargs):
        """Update the request item if its condition holds."""
        item = self.items.get(Key["request_id"])
        if item is None or item.get("status") != ExpressionAttributeValues[":pending"]:
            raise ClientError({"Error": {"Code": "ConditionalCheckFailedException"}}, "UpdateItem")
        item["status"] = ExpressionAttributeValues[":observed"]
        item.pop("expires_at_epoch")


def test_dynamodb_outbox_row_is_written_in_the_settlement_transaction_and_swept_after_the_grace():
    from aigp_console_api.providers.aws import observation_outbox as module

    table, clock = TransactionTable(), [1000]
    store = module.DynamoDBObservationOutboxCorrelation(
        "alpha-correlation", "alpha", resource=SimpleNamespace(Table=lambda _name: table), clock=lambda: clock[0])
    table.items["native-1"] = {"request_id": "native-1", "status": "settling", "lease_token": "lease",
                               "expires_at_epoch": 2000, "document_json": "{}"}
    table.fail = True  # the transaction fails as a whole: neither settled nor an outbox row
    with pytest.raises(ClientError):
        store.mark_settled_with_observation("native-1", outcome="success", lease_token="lease")
    assert table.items["native-1"]["status"] == "settling" and len(table.items) == 1
    table.fail = False
    assert store.mark_settled_with_observation("native-1", outcome="success", lease_token="lease").status == "settled"
    row = table.items[module.outbox_key("native-1")]
    assert (row["status"], row["native_request_id"], row["client_id"]) == ("observation-pending", "native-1", "alpha")
    assert "ttl" not in row and row["storage_retention_version"]  # no physical TTL (F7.1)
    assert store.pending_observations() == ()  # the SQS fast path gets the grace period first
    clock[0] += module.GRACE_SECONDS
    assert store.pending_observations() == ("native-1",)
    store.observed("native-1")
    store.observed("native-1")  # idempotent; an absent row is fine too
    store.observed("native-legacy")
    assert store.pending_observations() == ()
    table.items["forged"] = {**row, "request_id": "forged", "status": "observation-pending",
                             "expires_at_epoch": 0}
    with pytest.raises(ValueError, match="client and key"):
        store.pending_observations()


def test_dead_letter_alarm_watches_the_observation_dlq():
    loader = type("Loader", (yaml.SafeLoader,), {})
    loader.add_multi_constructor("!", lambda _loader, suffix, node: {suffix: _loader.construct_scalar(node)})
    resources = yaml.load((ROOT / "apps/console/infra/templates/shared-interceptors.yaml").read_text(),
                          Loader=loader)["Resources"]
    assert resources["ObservationQueue"]["Properties"]["RedrivePolicy"]["maxReceiveCount"] == 5
    alarm = resources["ObservationDeadLetterAlarm"]["Properties"]
    assert alarm["Dimensions"][0]["Value"] == {"GetAtt": "ObservationDeadLetterQueue.QueueName"}
    assert (alarm["Threshold"], alarm["ComparisonOperator"]) == (0, "GreaterThanThreshold")
    assert resources["ObservationSweeper"]["Properties"]["FunctionResponseTypes"] == ["ReportBatchItemFailures"]


def test_outbox_gateway_head_and_interceptor_agree_and_a_new_bundle_or_catalog_advances_n(monkeypatch):
    import aigp_console_api.providers.aws.platform_onboarding as platform
    from aigp_console_api.providers.aws import control_bundle_outbox as outbox

    h = host()
    monkeypatch.setattr(platform, "load_configuration", lambda: SimpleNamespace(shared_gateway=h.configuration))

    def publish(current, bundle, catalog):  # exactly what CTL-1's outbox deploys for a hub head
        enforced = outbox.enforced_bundle(SimpleNamespace(
            bundle_digest="sha256:" + bundle * 64, catalog=SimpleNamespace(sha256=catalog * 64)))
        hub = SimpleNamespace(scope_ref="hub:x", guardrails=GuardrailSettings(enabled=False),  # CTL-9 demo: no Guardrail
                              budgets=(), gateway_budget=CAPS, model_request=LIMITS)
        return outbox.advance_gateway_head(current, outbox.approved_client_versions(enforced), enforced, head=hub,
                                           hub_scope_ref="hub:x",
                                           verified=frozenset(current.clients) if current else frozenset())  # read-back verified both

    def call(identity, rpc):
        body = request()
        body["mcp"]["gatewayRequest"]["body"]["id"] = rpc
        return h.request(body, context(identity))

    first = publish(None, "a", "c")
    assert first.enforced == ENFORCED
    # One function both sides (shared_gateway.client_versions): what the outbox writes is what the interceptor admits.
    assert h._current_versions(first) == outbox.approved_client_versions(first.enforced)
    assert first.clients == head_for(h.configuration, alpha="quarantined", beta="quarantined").clients
    h.head.document = first = GatewayHead(enforced=first.enforced, clients={  # bindings verified later
        name: control.model_copy(update={"binding": "verified"}) for name, control in first.clients.items()})
    assert allowed(call("native-a1", "rpc-a1")) and allowed(call("native-a2", "rpc-a2"))
    bundle, catalog = publish(first, "b", "c"), publish(first, "a", "d")
    n_minus_1 = first.clients["alpha"].versions[0]
    assert bundle.clients["alpha"].versions == (version(h, "alpha", bundle.enforced), n_minus_1)
    assert catalog.clients["alpha"].versions[0] not in (n_minus_1, bundle.clients["alpha"].versions[0])
    h.head.document = bundle
    # In flight across the new bundle: N-1 settles with the full hold; new calls are admitted under N.
    assert allowed(h.response(response(identifier="rpc-a1"), context("native-a1")))
    assert h.correlations["alpha"].get("native-a1").status == "settled"
    assert allowed(call("native-b1", "rpc-b1"))
    assert h.routing.items["native-b1"]["configuration_digest"] == bundle.clients["alpha"].versions[0]
    # One more bundle retires the first version: its last in-flight response is refused (N-2).
    h.head.document = publish(bundle, "e", "c")
    status, error = refusal(h.response(response(identifier="rpc-a2"), context("native-a2")))
    assert (status, error["message"]) == (409, "CONTROL_BUNDLE_INVALID")


# --- EXE-5: custom interceptor chain (T4, I1 to I5) ---

from aigp_console_api.catalog_validation import MIN_INTERCEPTOR_CONCURRENCY  # noqa: E402
from aigp_console_api.onboarding.canonical import content_digest  # noqa: E402
from aigp_console_api.providers.aws.custom_interceptors import (  # noqa: E402
    ChainEntry,
    CustomInterceptorChain,
)

SHA = "c" * 44


def chain_entry(name, level="hub", **changes):
    """One interceptor chain entry at the given level."""
    fields = dict(function_arn=f"arn:aws:lambda:{REGION}:{ACCOUNT}:function:{name}:3", code_sha256=SHA,
                  level=level, phase="request", mode="ACTIVE")
    return ChainEntry(**{**fields, **changes})


class FakeLambdas:
    """Lambda stand-in: one answer per function name; records every envelope it receives."""

    def __init__(self, answers=None, sha=SHA):
        self.answers, self.sha, self.calls, self.configs = answers or {}, sha, [], []

    def configuration(self, arn):
        """Record the read and return the version and code SHA."""
        self.configs.append(arn)
        return {"Version": arn.rsplit(":", 1)[1], "CodeSha256": self.sha}

    def invoke(self, arn, payload):
        """Record the call and return the function's configured answer (allow by default)."""
        envelope = json.loads(payload)
        self.calls.append((arn.split(":")[6], envelope))
        answer = self.answers.get(arn.split(":")[6], {"decision": "allow"})
        return json.dumps(answer(envelope) if callable(answer) else answer).encode()


def chain_host(*entries, lambdas=None, configuration=None):
    """A host whose configuration carries the given interceptor chain."""
    h = host(configuration)
    h.chain = CustomInterceptorChain(lambdas or FakeLambdas())
    old = h.head.document.clients["alpha"]
    h.head.document = GatewayHead(enforced=ENFORCED, clients={**h.head.document.clients, "alpha": ClientControl.model_validate(
        {**old.model_dump(), "interceptors": [item.model_dump() for item in entries]})})
    return h


def with_days(days, name="alpha___query"):
    """A chain function that allows the call and sets the days parameter."""
    return lambda envelope: {"decision": "allow", "body": {**envelope["body"], "params": {
        "name": name, "arguments": {"days": days}}}}


def test_allowed_transform_is_revalidated_forwarded_and_rebinds_the_body_digest():
    days = "/params/arguments/days"
    h = chain_host(chain_entry("shape", kind="transform", transform_pointers=(days,)),
                   lambdas=FakeLambdas({"shape": with_days(5)}))
    output = h.request(request(), context())
    assert allowed(output)
    forwarded = output["mcp"]["transformedGatewayRequest"]["body"]
    assert forwarded["params"]["arguments"] == {"days": 5, "_aigp": {"user": "alpha", "client": "alpha"}}
    del forwarded["params"]["arguments"]["_aigp"]  # AIGP's own envelope is not the caller's body
    assert h.routing.items["native-request-1"]["request_body_digest"] == content_digest(forwarded)
    assert len(h.ledgers["alpha"]._reservations) == 2  # the holds follow the final body


@pytest.mark.parametrize(("answer", "pointers"), [
    (with_days(7, name="beta___query"), ("/params/arguments/days",)),  # the tool is not an allowed pointer
    (with_days(1000), ("/params/arguments/days",)),  # allowed field, but re-validation refuses the value
])
def test_transform_that_changes_the_tool_or_breaks_the_contract_is_refused_before_money(answer, pointers, caplog):
    h = chain_host(chain_entry("shape", kind="transform", transform_pointers=pointers),
                   lambdas=FakeLambdas({"shape": answer}))
    caplog.set_level("INFO")
    status, error = refusal(h.request(request(), context()))
    assert (status, error["message"]) == (403, "CUSTOM_INTERCEPTOR_DENIED") and no_money(h)
    assert any(getattr(item, "outcome", "").startswith("custom_interceptor_transform") for item in caplog.records)


def test_order_is_hub_then_spoke_and_the_envelope_is_minimal():
    events = []
    lambdas = FakeLambdas({name: (lambda envelope, name=name: events.append(name) or {"decision": "allow"})
                           for name in ("spoke-check", "hub-check")})
    h = chain_host(chain_entry("spoke-check", level="spoke", kind="transform",
                               transform_pointers=("/params/arguments/days",)),
                   chain_entry("hub-check", kind="transform", transform_pointers=("/params/arguments/days",)),
                   lambdas=lambdas)
    event = request()
    event["mcp"]["gatewayRequest"]["headers"]["Authorization"] = "Bearer secret-token"
    h.verifier = SimpleNamespace(verify=lambda _headers: ("alpha", frozenset({"aigp/invoke"}), None))
    assert allowed(h.request(event, context()))
    assert events == ["hub-check", "spoke-check"]
    for _name, envelope in lambdas.calls:
        assert "authorization" not in json.dumps(envelope).lower() and "secret-token" not in json.dumps(envelope)
        assert set(envelope) == {"schema_version", "phase", "request_id", "client_id", "scope_ref", "spoke_ref",
                                 "use_case", "method", "tool_name", "traceparent", "body"}
        assert envelope["request_id"] == "native-request-1"  # the idempotency key (I4)


def test_a_timeout_denies_and_a_shadow_entry_never_does(caplog):
    import threading
    release = threading.Event()
    slow = FakeLambdas({"slow": lambda _envelope: release.wait(5) and {"decision": "allow"},
                        "shadow": {"decision": "deny", "reason": "would_block"}})
    h = chain_host(chain_entry("slow", timeout_ms=50), lambdas=slow)
    try:
        assert refusal(h.request(request(), context()))[1]["message"] == "CUSTOM_INTERCEPTOR_DENIED" and no_money(h)
    finally:
        release.set()
    caplog.set_level("INFO")
    shadow = chain_host(chain_entry("shadow", mode="LOG_ONLY"), lambdas=slow)
    assert allowed(shadow.request(request(), context()))
    assert [(item.mode, item.outcome) for item in caplog.records if hasattr(item, "outcome")] == [
        ("LOG_ONLY", "would_block")]
    active = chain_host(chain_entry("shadow"), lambdas=slow)
    assert refusal(active.request(request(), context()))[1]["message"] == "CUSTOM_INTERCEPTOR_DENIED"


@pytest.mark.parametrize("arn", [
    f"arn:aws:lambda:{REGION}:{ACCOUNT}:function:check",  # unqualified
    f"arn:aws:lambda:{REGION}:{ACCOUNT}:function:check:live",  # alias
    f"arn:aws:lambda:{REGION}:{ACCOUNT}:function:check:$LATEST",
])
def test_unqualified_or_alias_arn_is_refused(arn):
    with pytest.raises(ValueError):
        chain_entry("check", function_arn=arn)


def test_code_sha256_mismatch_is_refused_at_cold_start_and_a_match_is_read_once():
    h = chain_host(chain_entry("check"), lambdas=FakeLambdas(sha="d" * 44))
    assert refusal(h.request(request(), context()))[1]["message"] == "CUSTOM_INTERCEPTOR_DENIED" and no_money(h)
    assert not h.chain.invoker.calls  # the mismatched code never runs
    good = chain_host(chain_entry("check"))
    assert allowed(good.request(request(), context("native-1")))
    second = request()
    second["mcp"]["gatewayRequest"]["body"]["id"] = "rpc-2"
    assert allowed(good.request(second, context("native-2")))
    assert len(good.chain.invoker.configs) == 1 and len(good.chain.invoker.calls) == 2


def test_draft_guardrail_is_refused_and_a_transformed_prompt_is_guarded_again_before_any_hold():
    with pytest.raises(ValueError):
        GuardrailRef(guardrail_identifier="gr-hub", version="DRAFT")
    configuration = config()
    configuration["clients"][0]["tools"][0]["route_kind"] = "model"
    h = chain_host(chain_entry("shape", kind="transform", transform_pointers=("/params/arguments/days",)),
                   lambdas=FakeLambdas({"shape": with_days(9)}), configuration=configuration)
    old = h.head.document.clients["alpha"]
    h.head.document = GatewayHead(enforced=ENFORCED, clients={**h.head.document.clients, "alpha": old.model_copy(
        update={"guardrails": (GuardrailRef(guardrail_identifier="gr-hub", version="3"),)})})

    class SecondInputBlocked(FakeGuardrails):
        def apply_guardrail(self, **kwargs):
            self.calls.append(kwargs)
            return {"action": "GUARDRAIL_INTERVENED" if len(self.calls) == 2 else "NONE"}

    h.guardrail_client = SecondInputBlocked()
    assert refusal(h.request(request(), context()))[1]["message"] == "GUARDRAIL_BLOCKED" and no_money(h)
    assert [call["source"] for call in h.guardrail_client.calls] == ["INPUT", "INPUT"]


def test_response_check_denies_after_settlement_and_a_missing_invoker_fails_closed():
    h = chain_host(chain_entry("answer-check", phase="response"),
                   lambdas=FakeLambdas({"answer-check": {"decision": "deny"}}))
    assert allowed(h.request(request(), context()))
    assert refusal(h.response(response(), context()))[1]["message"] == "CUSTOM_INTERCEPTOR_DENIED"
    assert h.correlations["alpha"].get("native-request-1").status == "settled"  # the tool ran; money settles
    with pytest.raises(ValueError):
        chain_entry("answer-shape", phase="response", kind="transform", transform_pointers=("/params/arguments/x",))
    unwired = chain_host(chain_entry("check"))
    unwired.chain = None
    assert refusal(unwired.request(request(), context()))[1]["message"] == "ADMISSION_DENIED" and no_money(unwired)


def test_custom_chain_grant_is_conditional_and_the_reserved_concurrency_covers_aigp():
    # The interceptor roles' policies are rendered from the catalog grants (T8.11).
    resources = _host_tool().load_planned_template(ROOT / "apps/console/infra/templates/shared-interceptors.yaml")["Resources"]
    callers = {resources[name]["Properties"]["RoleName"]["Ref"]: resources[name] for name in (
        "CustomInterceptorChainPolicy", "CustomInterceptorChainResponsePolicy")}
    assert set(callers) == {"RequestRole", "ResponseRole"}
    for policy in callers.values():
        assert policy["Condition"] == "HasCustomInterceptors"
        (statement,) = policy["Properties"]["PolicyDocument"]["Statement"]
        assert statement["Resource"] == {"Ref": "CustomInterceptorVersionArns"}
        assert set(statement["Action"]) == {"lambda:InvokeFunction", "lambda:GetFunctionConfiguration"}
    # Each custom Lambda reserves at least what AIGP's request and response functions can send it (I5).
    assert sum(resources[name]["Properties"]["ReservedConcurrentExecutions"]
               for name in ("RequestFunction", "ResponseFunction")) <= MIN_INTERCEPTOR_CONCURRENCY


# CTL-7: the budget levels in one ledger transaction per hold; a SESSION level is a native temporal policy.
SESSION = "s" * 40


def five_levels(h, *, session=None, agent="10", lob="10", breach="refuse", lob_breach="refuse"):
    """Set account, LOB, use-case and agent budget rules, plus a session rule if given."""
    from agentic_harness.core.control_bundle import BudgetRule
    levels = (("account", ACCOUNT, "100", "refuse"), ("lob", "spoke:alpha", lob, lob_breach),
              ("use_case", "use-case:alpha", "50", "refuse"), ("agent", "agent:alpha", agent, breach))
    rules = tuple(BudgetRule(level=level, scope_ref=ref, limit_usd=Decimal(limit), breach_action=action)
                  for level, ref, limit, action in levels + ((("session", "agent:alpha", session, breach),)
                                                             if session else ()))
    head = h.head.document
    h.head.document = head.model_copy(update={"clients": {**head.clients, "alpha": head.clients[
        "alpha"].model_copy(update={"budgets": rules})}})
    h.verifier = SimpleNamespace(verify=lambda headers: (headers["authorization"], frozenset({"aigp/invoke"}),
                                                         "runtime-session:" + SESSION))


def again(rpc_id="rpc-2", **kwargs):
    """A second request with a new JSON-RPC ID."""
    event = request(**kwargs)
    event["mcp"]["gatewayRequest"]["body"]["id"] = rpc_id
    return event


def held(ledger):
    """Reserved plus spent per budget scope, read from the ledger counters."""
    totals = {}
    for key, counter in ledger._counters.items():
        totals[key[3]] = totals.get(key[3], Decimal("0")) + counter.reserved + counter.spent
    return totals


def test_levels_are_held_on_one_reservation_per_component_and_no_hold_keys_a_caller_set_session():
    h = host()
    five_levels(h)
    assert allowed(h.request(request(), context()))
    reservations = list(h.ledgers["alpha"]._reservations.values())
    assert len(reservations) == 2  # the gateway and the tool component
    for reservation in reservations:
        scopes = {window.scope.value for window in reservation.windows}
        assert {"account", "lob", "use_case", "agent"} <= scopes and "session" not in scopes
        assert reservation.allocation.session_ref is None  # the policy-session header never keys a hold
        assert reservation.allocation.account_ref == ACCOUNT and reservation.allocation.lob_ref == "spoke:alpha"


def test_agent_level_refuses_and_warn_or_throttle_levels_keep_the_hold():
    h = host()
    five_levels(h, agent="0.2")
    assert allowed(h.request(request(), context("native-request-1")))
    assert not allowed(h.request(again(), context("native-request-2")))
    h = host()
    five_levels(h, lob="0.2", lob_breach="throttle")
    assert allowed(h.request(request(), context("native-request-1")))
    assert allowed(h.request(again(), context("native-request-2")))  # throttle is the Gateway rate limit
    assert held(h.ledgers["alpha"])["lob"] == Decimal("0.320010")


@pytest.mark.parametrize("session_ref", ["runtime-session:" + SESSION, None])
def test_a_session_budget_is_refused_as_a_temporal_policy_item_before_any_hold(session_ref):
    """Hop 2 carries the session only inside the WAT: a SESSION rule is a typed 409, never a 403 per agent call."""
    h = host()
    five_levels(h, session="10")
    h.verifier = SimpleNamespace(verify=lambda headers: (headers["authorization"], frozenset({"aigp/invoke"}),
                                                         session_ref))
    refused = h.request(request(), context())["mcp"]["transformedGatewayResponse"]
    assert refused["statusCode"] == 409 and "CONTROL_BUNDLE_INVALID" in json.dumps(refused)
    assert "ADMISSION_DENIED" not in json.dumps(refused)
    assert h.ledgers["alpha"]._reservations == {} and h.routing.items == {}


def test_policy_session_header_is_the_session_key_bound_to_the_verified_client():
    issuer = config()["issuer"]
    private = rsa.generate_private_key(public_exponent=65537, key_size=2048)
    verifier = CognitoMachineVerifier(issuer, allowed_clients={"alpha"}, jwks=SimpleNamespace(
        get_signing_key_from_jwt=lambda _token: SimpleNamespace(key=private.public_key())), now=lambda: NOW)
    claims = {"iss": issuer, "iat": int(NOW.timestamp()), "exp": int((NOW + timedelta(hours=1)).timestamp()),
              "client_id": "alpha", "token_use": "access", "scope": "aigp/invoke",
              "runtime_session_id": SESSION}  # a token claim never binds a session: the pool has no trigger
    bearer = "Bearer " + jwt.encode(claims, private, algorithm="RS256", headers={"kid": "reviewed-key"})
    sid = "12345678-1234-4234-8234-123456789012"
    assert verifier.verify({"authorization": bearer})[2] is None
    assert verifier.verify({"authorization": bearer, "X-Amzn-Bedrock-AgentCore-Policy-Session-Id": sid})[2] \
        == f"runtime-session:alpha:{sid}"
    for bad in ("", "a" * 129, "has space", "semi;colon"):
        with pytest.raises(ValueError):
            verifier.verify({"authorization": bearer, "x-amzn-bedrock-agentcore-policy-session-id": bad})
    with pytest.raises(ValueError):  # two spellings of the session header are ambiguous
        verifier.verify({"authorization": bearer, "x-amzn-bedrock-agentcore-policy-session-id": sid,
                         "X-Amzn-Bedrock-AgentCore-Policy-Session-Id": sid})


def test_no_control_caps_on_the_head_admit_nothing_and_hold_nothing():
    """Control owns the Gateway budget: a head without it (never published, unreadable) refuses before any hold."""
    h = host()
    h.head.document = head_for(h.configuration, caps=None)
    status, error = refusal(h.request(request(), context()))
    assert (status, error["message"]) == (409, "CONTROL_BUNDLE_INVALID")
    assert held(h.ledgers["alpha"]) == {} and h.routing.items == {}


def test_a_route_ceiling_above_controls_single_request_limit_is_refused_before_any_hold():
    h = host()
    tight = CAPS.model_copy(update={"single_request_limit_usd": Decimal("0.16")})  # the ceiling is 0.160005
    h.head.document = head_for(h.configuration, caps=tight)
    status, error = refusal(h.request(request(), context()))
    assert (status, error["message"]) == (403, "ADMISSION_DENIED")
    assert held(h.ledgers["alpha"]) == {}
    h.head.document = head_for(h.configuration)
    assert allowed(h.request(request(), context("native-request-2")))


def test_controls_day_caps_refuse_the_call_that_would_pass_them():
    h = host()
    day = CAPS.model_copy(update={"limits": tuple(
        item.model_copy(update={"amount_usd": Decimal("0.2")}) for item in CAPS.limits)})
    h.head.document = head_for(h.configuration, caps=day)
    assert allowed(h.request(request(), context("native-request-1")))
    assert not allowed(h.request(again(), context("native-request-2")))


def test_rules_naming_another_scope_fail_closed_before_any_hold():
    h = host()
    five_levels(h)
    from agentic_harness.core.control_bundle import BudgetRule
    head = h.head.document
    h.head.document = head.model_copy(update={"clients": {**head.clients, "alpha": head.clients[
        "alpha"].model_copy(update={"budgets": (
            BudgetRule(level="lob", scope_ref="spoke:beta", limit_usd=Decimal("1")),)})}})
    refused = h.request(request(), context())["mcp"]["transformedGatewayResponse"]
    assert refused["statusCode"] == 409 and "CONTROL_BUNDLE_INVALID" in json.dumps(refused)
    assert h.ledgers["alpha"]._reservations == {}


def test_hold_contention_is_retryable_and_never_admission_denied():
    from agentic_harness.governance.finops import BudgetContention
    h = host()
    def contended(*_args, **_kwargs):
        raise BudgetContention("budget reservation contention exceeded retry limit")
    h.ledgers["alpha"].reserve = contended
    denial = h.request(request(), context())["mcp"]["transformedGatewayResponse"]
    assert denial["statusCode"] == 503
    text = json.dumps(denial)
    assert "SETTLEMENT_UNAVAILABLE" in text and "ADMISSION_DENIED" not in text


def test_model_and_tool_calls_both_take_five_level_holds():
    configuration = config()
    alpha = configuration["clients"][0]
    model = copy.deepcopy(alpha["tools"][0])
    model.update(name="alpha___model", route_kind="model", target_id="target-model")
    alpha["tools"].append(model)
    h = host(configuration)
    five_levels(h)
    assert allowed(h.request(request(), context("native-request-1")))
    assert allowed(h.request(again(params={"name": "alpha___model", "arguments": {"days": 7}}),
                             context("native-request-2")))
    agents = [r for r in h.ledgers["alpha"]._reservations.values()
              if any(w.scope.value == "agent" for w in r.windows)]
    assert len(agents) == 4


def test_leaked_five_level_holds_past_their_deadline_are_settled_by_the_clean_up():
    h = host()
    five_levels(h)
    h.correlations["alpha"].put_if_absent = lambda *_a, **_k: (_ for _ in ()).throw(RuntimeError("crash"))
    assert not allowed(h.request(request(), context()))  # the holds exist, the correlation row does not
    ledger = h.ledgers["alpha"]
    ledger._gateway_expirations = {key: NOW - timedelta(seconds=1) for key in ledger._gateway_expirations}
    assert h.reconcile()["alpha"].settled == 2
    assert all(counter.reserved == 0 for counter in ledger._counters.values())
    assert all(row.status.value == "committed" for row in ledger._reservations.values())


# --- HTTP-class traffic ---------------------------------------------------------------------------------
# HTTP-class Gateway traffic through the interceptor host: a Runtime target (/{target}/invocations) and an
# inference target (/inference/model/{model}/invoke). The event shapes are the documented HTTP interceptor
# contract (https://docs.aws.amazon.com/bedrock-agentcore/latest/devguide/gateway-interceptors-types.html):
# an "http" key, base64 bodies, a response with no gatewayRequest. Local ports only; no AWS live evidence.

RUNTIME_PROMPT = closed({"prompt": {"type": "string", "maxLength": 4096}})
MODEL = "us.anthropic.claude-haiku-5-5"


def http_config():
    """The gateway configuration with an HTTP route."""
    data = config()
    alpha = data["clients"][0]
    component = alpha["tools"][0]["components"][0]
    alpha["projection"]["permitted_operations"] += ["http.invocations", "http.inference"]
    alpha["tools"] += [
        {"name": "probe-runtime", "target_id": "probe-runtime", "route_kind": "a2a", "argument_schema": RUNTIME_PROMPT,
         "metadata_schema_by_argument": {"fault": {"type": "string", "maxLength": 32, "enum": ["primary_server_error"]}},
         "components": [component]},
        {"name": MODEL, "target_id": "PrimaryModelTarget", "route_kind": "model",
         "argument_schema": model_request_schema(LIMITS),
         "components": [{**component, "component_ref": "component:model"}]},
    ]
    return data


def encoded(value):
    """Base64-encode a JSON value."""
    return base64.b64encode(json.dumps(value).encode()).decode()


def http_request(path="/probe-runtime/invocations", body=None, client="alpha", method="POST",
                 session="session-1"):
    """An interceptor request event for an HTTP route call."""
    body = {"prompt": "hello"} if body is None else body
    headers = {"authorization": client, "x-amzn-bedrock-agentcore-policy-session-id": session}
    return {"interceptorInputVersion": "1.0",
            "http": {"gatewayRequest": {"path": path, "httpMethod": method, "headers": headers,
                                        "body": encoded(body)}}}


def http_response(status=200, body=None, headers=None):
    """An interceptor response event for an HTTP route."""
    return {"interceptorInputVersion": "1.0",
            "http": {"gatewayRequest": None,
                     "gatewayResponse": {"statusCode": status, "headers": headers, "contentType": "application/json",
                                         "body": encoded(body if body is not None else {"answer": "hi"})}}}


def allowed_http(output):
    """Whether the interceptor let the HTTP request through."""
    return "transformedGatewayResponse" not in output["http"]


def refused(output):
    """The HTTP refusal the interceptor returned, if any."""
    transformed = output["http"].get("transformedGatewayResponse")
    if transformed is None:
        return None
    return transformed["statusCode"], json.loads(base64.b64decode(transformed["body"]))["error"]["code"]


def test_http_paths_classify_to_a_runtime_target_or_a_model():
    assert http_route("/probe-runtime/invocations", {}) == ("a2a", "probe-runtime")
    assert http_route(f"/inference/model/{MODEL}/invoke", {}) == ("model", MODEL)
    assert http_route("/inference/v1/messages", {"model": MODEL}) == ("model", MODEL)
    # np 2026-11-12: the Gateway may pass the path without its /inference prefix; the SDK URL-encodes the model ID
    assert http_route(f"/model/{MODEL}/invoke", {}) == ("model", MODEL)
    assert http_route("/inference/model/" + MODEL.replace(":", "%3A") + "/invoke", {}) == ("model", MODEL)
    for path in ("/mcp", "/probe-runtime/other", "/inference/v1/messages", "../x/invocations", None):
        with pytest.raises(ValueError):
            http_route(path, {})


@pytest.mark.parametrize(("path", "body", "tool"), [
    ("/probe-runtime/invocations", {"prompt": "hello"}, "probe-runtime"),
    ("/probe-runtime/invocations", {"prompt": "hello", "fault": "primary_server_error"}, "probe-runtime"),
    (f"/inference/model/{MODEL}/invoke", model_body(), MODEL),
])
def test_runtime_and_inference_calls_reserve_settle_at_ceiling_and_pass_the_answer_through(path, body, tool):
    h = host(http_config())
    ctx = context("native-http-1")
    admitted = h.request(http_request(path, body), ctx)
    if tool == "probe-runtime":  # DR18: the verified user and client headers, the body as sent
        assert admitted["http"]["transformedGatewayRequest"] == {
            "headers": {RUNTIME_USER_ID_HEADER: "alpha", RUNTIME_CLIENT_ID_HEADER: "alpha"},
            "body": http_request(path, body)["http"]["gatewayRequest"]["body"]}
    else:
        assert admitted == {"interceptorOutputVersion": "1.0", "http": {}}  # forwarded unchanged
    route = h.routing.get("native-http-1")
    assert route["status"] == "admitted" and route["tool_name"] == tool and route["method"].startswith("http/")
    assert h.correlations["alpha"].get("native-http-1").status == "reserved"
    released = h.response(http_response(), ctx)
    assert released == {"interceptorOutputVersion": "1.0", "http": {}}  # the target's answer, unchanged
    assert h.correlations["alpha"].get("native-http-1").status == "settled"
    # No AIGP receipt on HTTP: the tool component settles at its approved maximum (0.16), plus the gateway unit.
    assert sum(event.estimate.amount for event in h.ledgers["alpha"].events.values()) == Decimal("0.160005")
    operations = {row.payload.operation for row in h.projections["alpha"].rows.values()
                  if row.event_type == "trace"}
    assert operations == {route["method"].replace("/", ".")}


def test_a_console_token_is_admitted_on_the_second_bindings_route_and_refused_outside_it():
    """T8.3: the Console client sits in two bindings; the route it calls picks the binding."""
    data = http_config()
    beta = data["clients"][1]
    beta["client_id"] = "alpha"  # the Console sign-in client, in both bindings
    beta["projection"]["permitted_operations"] += ["http.invocations"]
    beta["tools"] += [{**data["clients"][0]["tools"][1], "name": "beta-runtime", "target_id": "beta-runtime"}]
    h = host(data)
    ctx = context("native-beta-1")
    assert "transformedGatewayResponse" not in h.request(http_request("/beta-runtime/invocations"), ctx)["http"]
    assert h.routing.get("native-beta-1")["binding"] == "scope:beta"
    assert allowed_http(h.response(http_response(), ctx))
    assert h.correlations["scope:beta"].get("native-beta-1").status == "settled"
    assert h.ledgers["scope:beta"].events and not h.ledgers["scope:alpha"].events
    assert refused(h.request(http_request("/other-runtime/invocations"), context("native-x"))) is not None
    beta["tools"][-1]["name"] = "probe-runtime"  # overlapping routes cannot name one binding
    with pytest.raises(ValueError, match="disjoint routes"):
        SharedGatewayConfiguration.model_validate(data)


def test_a_route_record_keyed_by_client_id_before_the_roll_settles_after_it():
    h = host(http_config())
    ctx = context("native-old-1")
    h.request(http_request(), ctx)
    del h.routing.items["native-old-1"]["binding"]  # as the interceptors wrote it before T8.3
    assert allowed_http(h.response(http_response(), ctx))
    assert h.correlations["alpha"].get("native-old-1").status == "settled"


def token_config():
    """The HTTP model route priced per token like the np catalog: at most 1,000 input and 100 output tokens."""
    data = http_config()
    model = data["clients"][0]["tools"][-1]
    base = model["components"][0]
    receipt = closed({"input_tokens": {"type": "integer", "minimum": 1, "maximum": 1000},
                      "output_tokens": {"type": "integer", "minimum": 1, "maximum": 100},
                      "amount": {"type": "string", "maxLength": 64},
                      "basis": {"type": "string", "maxLength": 64, "const": "reviewed-api-price"},
                      "provider_billing_final": {"type": "boolean", "const": False}})
    model["components"] = [
        {**base, "component_ref": f"component:model-{kind}", "unit_price_usd": price, "receipt_schema": receipt,
         "factors": [{"pointer": f"/usage/{kind}_tokens", "maximum": maximum}]}
        for kind, price, maximum in (("input", "0.0000044", 1000), ("output", "0.000022", 100))]
    return data


ANTHROPIC_REPLY = {"type": "message", "role": "assistant", "content": [{"type": "text", "text": "hi"}],
                   "stop_reason": "end_turn", "usage": {"input_tokens": 100, "output_tokens": 10}}
TOKEN_HEADERS = {"X-Amzn-Bedrock-Input-Token-Count": "200", "X-Amzn-Bedrock-Output-Token-Count": "40"}


@pytest.mark.parametrize(("body", "headers", "amount", "receipt"), [
    # the documented headers win over the body's usage block
    (ANTHROPIC_REPLY, TOKEN_HEADERS, Decimal("0.0000044") * 200 + Decimal("0.000022") * 40, "provider-header"),
    (ANTHROPIC_REPLY, None, Decimal("0.0000044") * 100 + Decimal("0.000022") * 10, "provider-body"),
    ({"answer": "hi"}, None, Decimal("0.0044") + Decimal("0.0022"), "missing"),  # fail safe: the approved maximum
    ({**ANTHROPIC_REPLY, "usage": {"input_tokens": -5, "output_tokens": 10}}, None,
     Decimal("0.0044") + Decimal("0.0022"), "missing"),  # a malformed receipt is no receipt
    (ANTHROPIC_REPLY, {**TOKEN_HEADERS, "X-Amzn-Bedrock-Input-Token-Count": "5000"},
     Decimal("0.0044") + Decimal("0.000022") * 40, {"model-input": "exceeds-hold", "model-output": "provider-header"}),
])
def test_a_model_call_settles_at_the_provider_usage_never_above_its_hold(body, headers, amount, receipt, caplog):
    h = host(token_config())
    ctx = context("native-usage-1")
    path, request_body = f"/inference/model/{MODEL}/invoke", model_body()
    assert h.request(http_request(path, request_body), ctx) == {"interceptorOutputVersion": "1.0", "http": {}}
    released = h.response(http_response(body=body, headers=headers), ctx)
    assert released == {"interceptorOutputVersion": "1.0", "http": {}}  # the answer passes through unchanged
    events = {event.attributes["component_ref"]: event for event in h.ledgers["alpha"].events.values()}
    assert sum(event.estimate.amount for event in events.values()) == amount + Decimal("0.000005")  # + gateway
    receipts = receipt if isinstance(receipt, dict) else {"model-input": receipt, "model-output": receipt}
    assert {ref.removeprefix("component:"): event.attributes["usage_receipt"]
            for ref, event in events.items() if ref != "component:gateway"} == receipts
    assert ("exceeds the approved hold" in caplog.text) is ("exceeds-hold" in receipts.values())
    assert held(h.ledgers["alpha"]) and all(c.reserved == 0 for c in h.ledgers["alpha"]._counters.values())


@pytest.mark.parametrize(("mutation", "status"), [
    ({"client": "gamma"}, 403),                                            # unknown identity
    ({"path": "/other-runtime/invocations"}, 403),                         # route outside the approval
    ({"path": "/inference/model/us.anthropic.claude-opus-5-5/invoke"}, 403),  # model outside the approval
    ({"body": {"prompt": "hello", "extra": 1}}, 403),                      # closed arguments
    ({"body": {"prompt": "hello", "fault": "other"}}, 403),                # metadata outside its schema
    ({"method": "GET"}, 403),
])
def test_http_refusals_are_http_shaped_and_reserve_nothing(mutation, status):
    h = host(http_config())
    output = h.request(http_request(**mutation), context("native-http-2"))
    assert refused(output)[0] == status
    assert h.correlations["alpha"].get("native-http-2") is None and not h.ledgers["alpha"].events


def test_http_replay_of_a_native_request_id_never_dispatches_twice():
    h = host(http_config())
    ctx = context("native-http-3")
    assert allowed_http(h.request(http_request(), ctx))
    assert allowed_http(h.request(http_request(), ctx))  # G-1: a Gateway retry before settlement continues
    h.response(http_response(), ctx)
    assert refused(h.request(http_request(), ctx))[0] == 409  # once settled, never dispatched again


def test_http_native_error_passes_through_unchanged_and_keeps_the_hold():
    h = host(http_config())
    ctx = context("native-http-4")
    h.request(http_request(), ctx)
    assert h.response(http_response(502, {"message": "runtime failed"}), ctx) == {
        "interceptorOutputVersion": "1.0", "http": {}}
    assert h.routing.get("native-http-4")["outcome"] == "outcome_unknown"


def test_mcp_traffic_is_unchanged_on_the_same_host():
    h = host(http_config())
    ctx = context("native-mcp-1")
    assert "transformedGatewayResponse" not in h.request(request(), ctx)["mcp"]
    native = response()
    assert h.response(native, ctx)["mcp"]["transformedGatewayResponse"] == native["mcp"]["gatewayResponse"]


# --- np model routes (np-approved-configuration.json) ----------------------------------------------------------
# host.py derives every stage's model routes from the REAL onboarding-agent kit (the ../onboarding-agent sibling),
# the hub catalog's model_alias_pattern and the one approved route template, priced from the AWS Price List.

NP_APPROVED = json.loads((ROOT / "apps/console/infra/config/np-approved-configuration.json").read_text(encoding="utf-8"))
NP_HUB = json.loads((ROOT / "apps/console/infra/config/np-hub-v4.json").read_text(encoding="utf-8"))
SIBLING = ROOT.parent / "onboarding-agent"
GATEWAY_URL = "https://aigp-np-gw-abc123.gateway.bedrock-agentcore.us-west-2.amazonaws.com/mcp"
needs_kit = pytest.mark.skipif(not (SIBLING / "kit/manifest.yaml").is_file(),
                               reason="needs the onboarding-agent checkout beside this repository")


def _host_tool():
    import importlib.util
    spec = importlib.util.spec_from_file_location("np_host_routes", ROOT / "apps/console/infra/tools/host.py")
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


# The hub owns the kit's models: host.py fills them with use_case_kit.with_hub_models from the catalog the hub file makes.
HUB_MODELS = json.loads((ROOT / tomllib.loads((ROOT / "apps/console/infra/config/np.toml").read_text(
    encoding="utf-8"))["np_acceptance"]["hub_file"]).read_text(encoding="utf-8"))["models"]


def np_kit():
    """The sibling kit's manifest."""
    kit = yaml.safe_load((SIBLING / "kit/manifest.yaml").read_text(encoding="utf-8"))
    for stage in kit["stages"]:
        stage["parameters"].update(PrimaryModelId=HUB_MODELS["primary"], SecondaryModelId=HUB_MODELS["fallback"])
    return kit


def np_limits():
    """The np hub's model request limits."""
    return ModelRequestLimits.model_validate(NP_HUB["model_request"])


def np_routes(fault_injection=True, kit=None):
    """The approved np model routes for the kit."""
    return _host_tool().approved_model_routes(NP_APPROVED["model_route"], kit or np_kit(), limits=np_limits(),
                                              catalog=NP_HUB, fault_injection=fault_injection)


def np_model_config():
    """The gateway configuration with the np model routes."""
    data = http_config()
    alpha = data["clients"][0]
    alpha["gateway_component"] = NP_APPROVED["client"]["gateway_component"]
    alpha["tools"] = np_routes()
    return data


def np_caps():
    """The np hub's gateway budget."""
    return GatewayBudget.model_validate(NP_HUB["gateway_budget"])


def np_alias(stage, kind):
    """The np model alias for a stage and kind."""
    model = next(item["parameters"]["PrimaryModelId"] for item in np_kit()["stages"] if item["name"] == stage)
    return NP_HUB["model_alias_pattern"].format(use_case="probe", stage=stage, kind=kind, model_id=model)


@needs_kit
def test_np_model_routes_cover_every_kit_stage_and_are_priced_at_the_fallback_model():
    """Every stage the kit promotes to has its own primary and drill alias and target; none is hand-typed. The
    interceptor sees the alias the agent sends and the Gateway may serve either model of the chain, so each route is
    priced at the secondary (fallback) Price List rates."""
    stages = np_kit()["stages"]
    assert {stage["name"] for stage in stages} == {"dev", "test", "prod"}
    routes = {tool["name"]: tool for tool in np_routes()}
    assert {name: tool["target_id"] for name, tool in routes.items()} == {
        np_alias(stage["name"], kind): f"{stage['parameters']['ResourcePrefix']}-model-primary"
        for stage in stages for kind in ("primary", "drill")}
    assert {tool["name"] for tool in np_routes(fault_injection=False)} == {
        np_alias(stage["name"], "primary") for stage in stages}  # production profile: no drill route
    evidence = NP_APPROVED["price_evidence"]
    secondary = {stage["parameters"]["SecondaryModelId"] for stage in stages}
    assert secondary == {NP_APPROVED["model_route"]["priced_model"]}
    (fallback,) = (row for row in evidence["models"] if row["model"] in secondary)
    for tool in routes.values():
        components = {component["component_ref"].rsplit("-", 1)[1]: component for component in tool["components"]}
        assert set(components) == {"input", "output"}
        for kind, component in components.items():
            # us. cross-Region profiles bill the *_standard usagetypes, never *_global_standard.
            assert fallback[kind]["usagetype"].endswith(f"_{kind}_tokens_standard-Units")
            assert component["price_source_ref"] == f"{evidence['service_code']}:{fallback[kind]['usagetype']}"
            assert Decimal(component["unit_price_usd"]) * 1_000_000 == Decimal(fallback[kind]["usd_per_1m_tokens"])
            assert component["price_version"].endswith(":" + evidence["price_list_version"])
    approved = SharedGatewayConfiguration.model_validate(np_model_config())  # the closed schema takes them all
    assert len(approved.clients[0].tools) == 6


@needs_kit
def test_a_stage_whose_fallback_model_differs_from_the_priced_route_is_refused():
    kit = np_kit()
    kit["stages"][1]["parameters"]["SecondaryModelId"] = "us.anthropic.claude-haiku-5-5"
    with pytest.raises(ValueError, match="priced at"):
        np_routes(kit=kit)


@needs_kit
def test_the_np_route_ceiling_at_opus_rates_is_under_controls_single_request_limit():
    """Control's model_request maxima give the ceiling: 1,024 + 6 x 8,000 + 90,000 = 139,024 input characters held as
    139,024 input tokens, plus max_tokens 600, at the Opus (fallback) rates: 0.6249106 USD, under 1.00."""
    limits = np_limits()
    assert limits.input_chars == 1_024 + 6 * 8_000 + 90_000 == 139_024
    for tool in np_routes():
        assert tool["argument_schema"] == model_request_shape()  # T10.3: no copy of the head's limits
        factors = {c["component_ref"].rsplit("-", 1)[1]: c["factors"][0]["maximum"] for c in tool["components"]}
        assert factors == {"input": 139_024, "output": 600}
        ceiling = Decimal(NP_APPROVED["client"]["gateway_component"]["unit_price_usd"]) + sum(
            Decimal(c["unit_price_usd"]) * c["factors"][0]["maximum"] for c in tool["components"])
        assert ceiling == Decimal("0.6249106") <= np_caps().single_request_limit_usd == Decimal("1.00")


def np_search_routes(kit=None, route=None):
    """The approved np search routes for the kit."""
    tool = _host_tool()
    template = yaml.load((SIBLING / "kit/search-docs.yaml").read_text(encoding="utf-8"), Loader=tool.CfnLoader)
    return tool.approved_tool_routes(route or NP_APPROVED["tool_route"], kit or np_kit(), template)


def np_search_config():
    """The gateway configuration with the np search routes."""
    data = config()
    alpha = data["clients"][0]
    alpha["gateway_component"] = NP_APPROVED["client"]["gateway_component"]
    search = np_search_routes()
    alpha["tools"] = [*alpha["tools"][:1], *search]  # the binding's own route plus the agent's search routes
    # As host.py builds it (#336): the Runtime agent's Token Vault M2M client holds every non-a2a route.
    alpha["agent_client"] = {"client_id": "alphaagent", "required_scopes": ["aigp/agent"],
                             "tools": [tool["name"] for tool in search]}
    return data


def np_search_host():
    """A host with the np search configuration."""
    h = host(np_search_config())
    h.head.document = head_for(h.configuration, caps=np_caps())
    as_identity(h, {"aigp/agent"})
    return h


def agent_request(params):
    """An MCP request carrying the given params."""
    event = request(params=params)
    event["mcp"]["gatewayRequest"]["headers"]["authorization"] = "alphaagent"
    return event


@needs_kit
def test_np_search_docs_routes_are_derived_per_kit_stage_and_priced_from_the_price_list():
    """Name and target from the kit's SearchDocsTarget per stage ResourcePrefix (Build); every unit price is one Price
    List row; the ceiling (Lambda request + 15 s x 256 MB + 2,000 query tokens + one S3 Vectors query) is
    0.00017637175 USD with the Gateway unit, under Control's single-request limit."""
    stages = np_kit()["stages"]
    routes = np_search_routes()
    assert {tool["name"]: tool["target_id"] for tool in routes} == {
        f"{s['parameters']['ResourcePrefix']}-search-docs___search_docs": f"{s['parameters']['ResourcePrefix']}-search-docs"
        for s in stages}
    assert "probe-search-docs___search_docs" in {tool["name"] for tool in routes}  # the name use_case_kit gives the agent
    rows = {f"{row['service_code']}:{row['usagetype']}": Decimal(row["usd"])
            for row in NP_APPROVED["price_evidence"]["tool_rows"]}
    per_unit = {"AWSLambda:USW2-Lambda-GB-Second": Decimal(1_024_000), "AmazonBedrock:USW2-TitanEmbeddingV2-Text-input-tokens":
                Decimal(1_000), "AmazonS3:USW2-Vectors-Query-Returned-Bytes": Decimal(1_024)}
    for tool in routes:
        assert tool["argument_schema"]["required"] == ["query", "top_k"]
        for component in tool["components"]:
            source = component["price_source_ref"]
            assert Decimal(component["unit_price_usd"]) * per_unit.get(source, 1) == rows[source]
        ceiling = Decimal(NP_APPROVED["client"]["gateway_component"]["unit_price_usd"]) + sum(
            Decimal(c["unit_price_usd"]) * math.prod(f["maximum"] for f in c["factors"]) for c in tool["components"])
        assert ceiling == Decimal("0.00017637175") <= np_caps().single_request_limit_usd
    assert len(SharedGatewayConfiguration.model_validate(np_search_config()).clients[0].tools) == 4


@needs_kit
@pytest.mark.parametrize("prefix", ["probe", "probetest", "probeprod"])
def test_the_agents_search_docs_call_is_admitted_on_each_stage(prefix):
    h = np_search_host()
    event = agent_request({"name": f"{prefix}-search-docs___search_docs",
                           "arguments": {"query": "Which Python?", "top_k": 4}})  # the agent's exact call
    assert allowed(h.request(event, context(f"native-search-{prefix}")))
    assert h.routing.items[f"native-search-{prefix}"]["client_id"] == "alpha"  # charged to the agent's binding


def search_result(payload):
    """The kit Lambda's reply as the Gateway returns it: one JSON text block, no AIGP usage receipt."""
    return {"content": [{"type": "text", "text": json.dumps(payload)}], "isError": False}


@needs_kit
def test_a_search_docs_result_without_a_receipt_settles_at_its_approved_ceiling():
    h = np_search_host()
    ctx = context("native-search-settle")
    h.request(agent_request({"name": "probe-search-docs___search_docs", "arguments": {"query": "q", "top_k": 4}}), ctx)
    assert allowed(h.response(response(result=search_result({"results": [{"doc_id": "d", "text": "t"}]})), ctx))
    assert h.correlations["alpha"].get("native-search-settle").status == "settled"
    charged = sum(event.estimate.amount for event in h.ledgers["alpha"].events.values())
    assert charged == Decimal("0.00017637175") <= np_caps().single_request_limit_usd


@needs_kit
@pytest.mark.parametrize("result", [
    search_result({"results": [], "usage": {"calls": 1}}),  # a receipt that is present is checked exactly
    {"content": [{"type": "text", "text": "{}"}], "isError": True},  # a tool error never proves success
])
def test_a_present_but_wrong_receipt_or_a_tool_error_never_settles_as_success(result):
    h = np_search_host()
    ctx = context("native-search-bad")
    h.request(agent_request({"name": "probe-search-docs___search_docs", "arguments": {"query": "q", "top_k": 4}}), ctx)
    h.response(response(result=result), ctx)
    assert not h.ledgers["alpha"].events  # no exact usage: the SDK keeps the full hold (UNKNOWN), never a success


@needs_kit
@pytest.mark.parametrize("params", [
    {"name": "probe-search-docs___delete_docs", "arguments": {"query": "q", "top_k": 4}},  # unknown tool
    {"name": "probe-search-docs___search_docs", "arguments": {"query": "q" * 2001, "top_k": 4}},
    {"name": "probe-search-docs___search_docs", "arguments": {"query": "q", "top_k": 11}},
    {"name": "probe-search-docs___search_docs", "arguments": {"query": "q", "top_k": 4, "filter": "x"}},
])
def test_an_unknown_tool_or_an_out_of_bounds_search_is_refused_before_money(params):
    h = np_search_host()
    assert not allowed(h.request(agent_request(params), context()))
    assert no_money(h)


@needs_kit
def test_a_kit_whose_tool_arguments_or_embedding_model_differ_is_refused():
    kit = np_kit()
    kit["stages"][2]["parameters"]["EmbeddingModelId"] = "cohere.embed-v4:0"
    with pytest.raises(ValueError, match="priced at"):
        np_search_routes(kit=kit)
    route = copy.deepcopy(NP_APPROVED["tool_route"])
    del route["argument_bounds"]["top_k"]
    with pytest.raises(ValueError, match="differ from the approved"):
        np_search_routes(route=route)


def test_the_approved_configuration_holds_no_request_maxima_or_budget():
    """Control owns them; the data file holds prices and the stage-free route template only."""
    route = NP_APPROVED["model_route"]
    assert "argument_schema" not in route and all("factors" not in c and "receipt_schema" not in c
                                                  for c in route["components"])
    assert "budget_policy" not in NP_APPROVED["client"]
    assert not [tool for tool in NP_APPROVED["client"]["tools"] if tool["route_kind"] == "model"]


def agent_kwargs(model, *, history=6, documents=4, document_chars=20_000):
    """The onboarding agent's real Converse call (agent.py ask): system prompt, history, documents, max_tokens 600."""
    import importlib.util
    import sys
    path = SIBLING / "src/onboarding_agent/agent.py"
    spec = importlib.util.spec_from_file_location("np_onboarding_agent", path)
    agent = importlib.util.module_from_spec(spec)
    sys.modules[spec.name] = agent
    spec.loader.exec_module(agent)
    docs = tuple(agent.Document(doc_id=f"doc-{index}", text="x" * document_chars) for index in range(documents))
    turns = [("user" if index % 2 == 0 else "assistant", "y" * 4096 if index % 2 == 0 else "z" * 8000)
             for index in range(history)]
    messages = [{"role": role, "content": [{"text": text}]} for role, text in turns]
    messages.append({"role": "user", "content": [{"text": agent._user_turn("q" * 4096, docs)}]})
    return {"modelId": model, "system": [{"text": agent.SYSTEM_PROMPT}], "messages": messages,
            "inferenceConfig": {"maxTokens": np_limits().max_tokens}}  # as onboarding-agent #29 sends it


def sdk_body(kwargs):
    """The request body the SDK gateway client sends for the arguments."""
    from agentic_harness.control_plane.gateway.client import AgenticGatewayClient
    from agentic_harness.control_plane.gateway.testing import (
        RecordingTransport,
        StaticSigner,
        json_response,
    )

    reply = {"type": "message", "role": "assistant", "content": [{"type": "text", "text": "hi"}],
             "stop_reason": "end_turn", "usage": {"input_tokens": 10, "output_tokens": 1}}
    transport = RecordingTransport([json_response(json.dumps(reply))])
    AgenticGatewayClient(GATEWAY_URL, REGION, signer=StaticSigner(), transport=transport).converse(kwargs)
    (sent,) = transport.requests
    return sent["url"].removeprefix(GATEWAY_URL.removesuffix("/mcp")), json.loads(sent["body"]), reply


@needs_kit
@pytest.mark.parametrize("stage", ["dev", "test", "prod"])
@pytest.mark.parametrize("kind", ["primary", "drill"])
def test_the_agents_largest_real_call_on_each_stage_alias_is_admitted_and_settles_at_its_usage(stage, kind):
    alias = np_alias(stage, kind)
    path, body, reply = sdk_body(agent_kwargs(alias))
    assert path == f"/inference/model/{alias}/invoke"  # the interceptor sees the alias
    assert set(body) == {"anthropic_version", "system", "messages", "max_tokens"}  # no temperature (onb #29)
    h = host(np_model_config())
    h.head.document = head_for(h.configuration, caps=np_caps())
    ctx = context(f"native-np-{stage}-{kind}")
    assert h.request(http_request(path, body), ctx) == {"interceptorOutputVersion": "1.0", "http": {}}
    h.response(http_response(body=reply), ctx)
    charged = sum(event.estimate.amount for event in h.ledgers["alpha"].events.values())
    # The reply's own usage (10 input, 1 output) at the Opus rates plus the gateway unit, not the 0.6249106 ceiling.
    assert charged == Decimal("0.0000044") * 10 + Decimal("0.000022") + Decimal("0.000005") == Decimal("0.000071")


@needs_kit
@pytest.mark.parametrize("change", [
    lambda k: k["messages"].insert(0, {"role": "user", "content": [{"text": "x" * 9000}]}),  # a second large turn
    lambda k: k["messages"].insert(0, {"role": "user", "content": [{"text": "x"}]}),  # an eighth message
    lambda k: k["inferenceConfig"].update(maxTokens=601),
    lambda k: k["inferenceConfig"].update(temperature=1.5),
    lambda k: k["system"][0].update(text="s" * 1025),
])
def test_a_call_past_any_approved_maximum_is_refused_before_any_hold(change):
    kwargs = agent_kwargs(np_alias("dev", "primary"))
    change(kwargs)
    path, body, _ = sdk_body(kwargs)
    h = host(np_model_config())
    h.head.document = head_for(h.configuration, caps=np_caps())
    assert h.request(http_request(path, body), context("native-np-over"))["http"]["transformedGatewayResponse"][
        "statusCode"] >= 400
    assert held(h.ledgers["alpha"]) == {}


@needs_kit
def test_a_raw_model_id_is_not_an_approved_route():
    """An agent cannot skip its stage's rule: the real model IDs the rules pin are no approved model route."""
    names = {tool["name"] for tool in np_routes()}
    models = {stage["parameters"][key] for stage in np_kit()["stages"] for key in ("PrimaryModelId", "SecondaryModelId")}
    assert not models & names


def test_the_appconfig_reader_never_asks_for_a_poll_interval_aws_refuses():
    # live 2026-11-12: RequiredMinimumPollIntervalInSeconds=10 failed every StartConfigurationSession (minimum 15)
    import botocore.session

    from aigp_console_api.providers.aws import override_reader

    shape = botocore.session.get_session().get_service_model("appconfigdata").operation_model(
        "StartConfigurationSession").input_shape.members["RequiredMinimumPollIntervalInSeconds"]
    assert override_reader.MIN_POLL_SECONDS >= shape.metadata["min"]
    with pytest.raises(ValueError):
        override_reader.AppConfigDocumentReader(None, dict, application="a", environment="e", profile="p",
                                                poll_interval_seconds=shape.metadata["min"] - 1)


@pytest.mark.parametrize(("extra_headers", "expected"), [
    ({}, {}),
    ({"X-Amzn-Bedrock-AgentCore-Policy-Session-Id": "sess-1"},
     {"x-amzn-bedrock-agentcore-policy-session-id": "sess-1"}),
    ({"x-amzn-bedrock-agentcore-policy-session-id": "sess-1", "X-Amz-Bedrock-AgentCore-Identity-WAT": "secret-wat"},
     {"x-amzn-bedrock-agentcore-policy-session-id": "sess-1", "x-amz-bedrock-agentcore-identity-wat-present": True}),
])
def test_each_verified_hop_logs_its_policy_session_and_wat_presence_never_the_token(caplog, extra_headers, expected):
    """np_acceptance policy-session reads this line; an absent session is no key (a null would read as a value)."""
    h, event = host(), request()
    event["mcp"]["gatewayRequest"]["headers"].update(extra_headers)
    with caplog.at_level("INFO", logger="aigp_console_api.providers.aws.shared_gateway"):
        h.request(event, context())
    [record] = [item for item in caplog.records if item.getMessage() == "Gateway identity verified"]
    fields = {key: value for key, value in vars(record).items() if key.startswith("x-amz")}
    assert fields == expected and record.client_id
    assert "secret-wat" not in repr(vars(record))


V2 = "aigp.gateway-overrides.v2"  # caps need the v2 document


def budget_cap(scope="scope:alpha", limit="0.000001", minutes=10, action="cap_budget"):
    """The np budget check's probe: an expiring budget cap on the overrides channel (no hub publish)."""
    return TargetAvailabilityOverride(
        override_ref="override:cap", target_ref="budget:use_case", routing_scope=scope, action=action,
        reason_code="budget_capped", expires_at=NOW + timedelta(minutes=minutes), version=1,
        requested_by_ref="persona:executor", authorization_decision_ref="decision:1",
        created_at=NOW - timedelta(minutes=1), budget_limit_usd=Decimal(limit) if action == "cap_budget" else None)


def test_a_live_budget_cap_refuses_the_hold_with_budget_exceeded_and_never_loosens_a_budget():
    h = host()
    h.overrides.document = GatewayOverrides(schema_version=V2, overrides=(budget_cap(),))
    status, error = refusal(h.request(request(), context()))
    assert (status, error["message"]) == (403, "BUDGET_EXCEEDED")
    assert all(not ledger._reservations for ledger in h.ledgers.values())  # the hold itself was refused
    assert allowed(h.request(request("beta"), context("native-beta")))  # another scope keeps its budget
    # A cap above the Control rule's limit, on a Control rule that only warns: the lower limit wins and it refuses.
    h = host()
    five_levels(h)
    head = h.head.document
    rules = tuple(rule.model_copy(update={"limit_usd": Decimal("0.000001"), "breach_action": "warn"})
                  if rule.level == "use_case" else rule for rule in head.clients["alpha"].budgets)
    h.head.document = head.model_copy(update={"clients": {**head.clients, "alpha": head.clients["alpha"].model_copy(
        update={"budgets": rules})}})
    h.overrides.document = GatewayOverrides(schema_version=V2, overrides=(budget_cap(limit="1000"),))
    assert refusal(h.request(request(), context()))[1]["message"] == "BUDGET_EXCEEDED"


@pytest.mark.parametrize("cap", [budget_cap(minutes=-0.5), budget_cap(action="restore")])
def test_an_expired_or_restored_budget_cap_holds_nothing(cap):
    h = host()
    h.overrides.document = GatewayOverrides(schema_version=V2, overrides=(cap,))
    assert allowed(h.request(request(), context()))


def test_an_unreadable_or_v1_capped_overrides_document_fails_closed_and_never_drops_the_cap():
    with pytest.raises(ValueError):  # v1 predates the cap: a v1 document carrying one is invalid, so the reader refuses
        GatewayOverrides(schema_version="aigp.gateway-overrides.v1", overrides=(budget_cap(),))
    assert GatewayOverrides(schema_version="aigp.gateway-overrides.v1").overrides == ()  # the foundation's first one
    h = host()
    h.overrides.document = OverridesStale("invalid")
    status, error = refusal(h.request(request(), context()))
    assert (status, error["message"]) == (503, "CONTROL_BUNDLE_INVALID") and no_money(h)


def test_only_a_lambda_tool_gets_the_aigp_identity_and_the_default_keeps_old_digests():
    lambda_config = config()
    before = client_configuration_digest(SharedGatewayConfiguration.model_validate(lambda_config),
                                         SharedGatewayConfiguration.model_validate(lambda_config).clients[0])
    lambda_config["clients"][0]["tools"][0]["target_type"] = "lambda"
    approved = SharedGatewayConfiguration.model_validate(lambda_config)
    assert client_configuration_digest(approved, approved.clients[0]) == before  # the default is not in the dump
    other = config()
    other["clients"][0]["tools"][0]["target_type"] = "mcp-server"
    h = host(other)
    event = request()
    event["mcp"]["gatewayRequest"]["headers"]["x-amzn-bedrock-agentcore-policy-session-id"] = "conv-1"
    output = h.request(copy.deepcopy(event), context())
    forwarded = output["mcp"].get("transformedGatewayRequest", {"body": event["mcp"]["gatewayRequest"]["body"]})
    assert allowed(output) and "_aigp" not in forwarded["body"]["params"]["arguments"]  # not for a non-Lambda target
    output = host().request(copy.deepcopy(event), context())
    assert output["mcp"]["transformedGatewayRequest"]["body"]["params"]["arguments"]["_aigp"] == {
        "user": "alpha", "client": "alpha", "session": "conv-1"}


def test_a_runtime_call_carries_the_verified_user_and_client_over_any_value_the_caller_sent():
    event = http_request()
    event["http"]["gatewayRequest"]["headers"].update({RUNTIME_USER_ID_HEADER: "someone-else",
                                                       RUNTIME_CLIENT_ID_HEADER.lower(): "other-client"})
    headers = host(http_config()).request(event, context("native-spoof"))["http"]["transformedGatewayRequest"]["headers"]
    assert headers == {RUNTIME_USER_ID_HEADER: "alpha", RUNTIME_CLIENT_ID_HEADER: "alpha"}


def test_each_admitted_request_logs_one_join_line_and_holds_carry_the_session_and_trace(caplog):
    h = host(http_config())
    event = http_request(session="conv-7")
    event["http"]["gatewayRequest"]["headers"]["traceparent"] = TRACE
    with caplog.at_level(logging.INFO, logger="aigp_console_api.providers.aws.shared_gateway"):
        h.request(event, context("native-join"))
    (line,) = [record for record in caplog.records if record.getMessage() == "aigp.call"]
    assert (line.event, getattr(line, "session.id"), getattr(line, "enduser.id"), getattr(line, "aigp.client.id"),
            line.trace_id, line.request_id) == ("aigp.call", "conv-7", "alpha", "alpha", TRACE.split("-")[1],
                                                "native-join")
    assert [item["amount"] for item in line.reservations] == ["0.000005", "0.16"] and all(
        item["id"] for item in line.reservations)
    assert {(item.session_id, item.trace_id) for item in h.ledgers["alpha"]._requests} == {
        ("conv-7", TRACE.split("-")[1])}



def test_each_settled_response_logs_one_response_join_line_on_the_same_keys_never_the_body(caplog):
    h = host(http_config())
    event = http_request(session="conv-8")
    event["http"]["gatewayRequest"]["headers"]["traceparent"] = TRACE
    h.request(event, context("native-answer"))
    with caplog.at_level(logging.INFO, logger="aigp_console_api.providers.aws.shared_gateway"):
        h.response(http_response(body={"answer": "secret words"}), context("native-answer"))
    (line,) = [record for record in caplog.records if record.getMessage() == "aigp.call.response"]
    assert (line.event, getattr(line, "session.id"), line.trace_id, line.request_id, line.outcome, line.status) == (
        "aigp.call.response", "conv-8", TRACE.split("-")[1], "native-answer", "success", 200)
    body = encoded({"answer": "secret words"})  # the body as the Gateway returned it
    assert line.response_bytes == len(body) and Decimal(line.settled_amount) > 0
    assert "secret" not in body and body not in json.dumps({key: str(value) for key, value in vars(line).items() if key != "msg"})

# EXE-6: retry and settlement safety (T2, T7, G-1, G-2, G-3, G-6, G-8).


def test_client_retry_same_rpc_id_and_body_returns_the_cached_settled_answer():
    h = host()
    assert allowed(h.request(request(), context("native-first")))
    # Before the answer is settled and cached a retry cannot be answered: withheld, not retryable.
    status, error = refusal(h.request(request(), context("native-retry")))
    assert (status, error["message"]) == (403, "RESPONSE_WITHHELD")
    answered = h.response(response(), context("native-first"))
    retried = h.request(request(), context("native-retry"))
    assert retried["mcp"]["transformedGatewayResponse"] == {
        "statusCode": 200, "body": answered["mcp"]["transformedGatewayResponse"]["body"]}
    # T2 (b): charged once; the retry took no routing claim, hold or usage event.
    assert "native-retry" not in h.routing.items
    assert len(h.ledgers["alpha"]._reservations) == 2 and len(h.ledgers["alpha"].events) == 2


def test_client_retry_same_rpc_id_different_body_is_refused_non_retryable():
    h = host()
    assert allowed(h.request(request(), context("native-first")))
    h.response(response(), context("native-first"))
    changed = request()
    changed["mcp"]["gatewayRequest"]["body"]["params"]["arguments"]["days"] = 8
    status, error = refusal(h.request(changed, context("native-changed")))
    assert (status, error["message"]) == (409, "REQUEST_REPLAY")
    assert error["data"]["reason"] == REFUSAL_CATALOGUE["REQUEST_REPLAY"].reason
    # A new RPC id is a new request, charged as one.
    assert allowed(h.request(again(), context("native-new")))
    assert len(h.ledgers["alpha"]._reservations) == 4


def test_unproven_settlement_withholds_the_answer_with_403_never_503():
    h = host()
    assert allowed(h.request(request(), context()))
    h.ledgers["alpha"].commit_with_usage = lambda *_a: (_ for _ in ()).throw(RuntimeError("ledger down"))
    status, error = refusal(h.response(response(), context()))
    assert (status, error["message"]) == (403, "RESPONSE_WITHHELD")
    # Request-side contention keeps SETTLEMENT_UNAVAILABLE 503 (test_hold_contention_is_retryable...).


def test_response_after_the_reconciler_window_returns_the_answer_with_a_conservative_charge():
    h = host()
    assert allowed(h.request(request(), context()))
    h.correlations["alpha"]._clock = lambda: int(NOW.timestamp()) + 1000  # past the 900 s correlation TTL
    native = response()
    output = h.response(native, context())
    assert output["mcp"]["transformedGatewayResponse"] == native["mcp"]["gatewayResponse"]  # G-6: not 503
    record = h.correlations["alpha"].get("native-request-1")
    assert (record.status, record.outcome) == ("settled", "reconciled-conservative")
    assert sum(h.ledgers["alpha"]._actuals.values()) == Decimal("0.160005")


def test_failed_admitted_write_releases_the_pre_dispatch_holds_at_once():
    h = host()
    h.routing.admitted = lambda *_a: (_ for _ in ()).throw(RuntimeError("controlled admission write failure"))
    assert refusal(h.request(request(), context()))[1]["message"] == "ADMISSION_DENIED"
    assert all(row.status == "released" for row in h.ledgers["alpha"]._reservations.values())
    assert h.correlations["alpha"].get("native-request-1").status == "settled"


def test_dynamodb_routing_claim_continues_a_gateway_retry_and_refuses_a_different_request():
    storage = AliasTable()
    clock = {"now": NOW}
    routing = DynamoDBGatewayRouting(storage, now=lambda: clock["now"])
    route = {"client_id": "alpha", "method": "ping", "rpc_id_digest": "digest",
             "tool_name": "", "started_at": NOW.isoformat(), "configuration_digest": "sha256:" + "a" * 64}
    assert routing.claim("native", route, 900)
    retry = dict(route, started_at=(NOW + timedelta(seconds=2)).isoformat())
    assert routing.claim("native", retry, 900)  # G-1: same identity, inside the timeout
    assert routing.claim("native", dict(route, method="tools/list"), 900) is False
    clock["now"] += timedelta(seconds=901)
    assert routing.claim("native", route, 900) is False


def test_settlement_lease_covers_the_response_function_timeout_plus_margin():
    from aigp_console_api.providers.aws.shared_gateway_configuration import (
        MIN_CORRELATION_TTL_SECONDS,
        SETTLEMENT_LEASE_SECONDS,
    )

    class Loader(yaml.SafeLoader):
        pass
    Loader.add_multi_constructor("!", lambda loader, _tag, node: None)
    template = ROOT / "apps/console/infra/templates/shared-interceptors.yaml"
    resources = yaml.load(template.read_text(), Loader=Loader)["Resources"]
    request_timeout = resources["RequestFunction"]["Properties"]["Timeout"]
    response_timeout = resources["ResponseFunction"]["Properties"]["Timeout"]
    assert SETTLEMENT_LEASE_SECONDS >= response_timeout + 30
    assert MIN_CORRELATION_TTL_SECONDS >= request_timeout + response_timeout + 30


def test_correlation_ttl_invariant_is_checked_at_config_time():
    with pytest.raises(ValueError):
        SharedGatewayConfiguration.model_validate(dict(config(), correlation_ttl_seconds=119))
    SharedGatewayConfiguration.model_validate(dict(config(), correlation_ttl_seconds=120))


def test_response_with_stale_control_state_is_withheld_not_retryable():
    h = host()
    assert allowed(h.request(request(), context()))
    h.head.document = OverridesStale("old")
    status, error = refusal(h.response(response(), context()))
    assert (status, error["message"]) == (403, "RESPONSE_WITHHELD")


def test_a_call_over_the_signed_heads_max_tokens_is_refused_and_a_head_without_limits_refuses_model_routes():
    """T10.3: a head with max_tokens 1024 under the approved shape (no limits); no host.py step in between."""
    assert _host_tool().model_request_shape is model_request_shape  # the approved configuration's one builder
    data = http_config()
    data["clients"][0]["tools"][-1]["argument_schema"] = model_request_shape()
    path = f"/inference/model/{MODEL}/invoke"
    h = host(data)
    h.head.document = head_for(h.configuration, limits=LIMITS.model_copy(update={"max_tokens": 1024}))
    assert refused(h.request(http_request(path, model_body(2048)), context("native-big"))) == (
        403, "ADMISSION_DENIED") and no_money(h)
    assert allowed_http(h.request(http_request(path, model_body(1024)), context("native-fits")))
    unlimited = host(data)
    unlimited.head.document = head_for(unlimited.configuration, limits=None)
    assert refused(unlimited.request(http_request(path, model_body()), context("native-none"))) == (
        409, "CONTROL_BUNDLE_INVALID") and no_money(unlimited)
