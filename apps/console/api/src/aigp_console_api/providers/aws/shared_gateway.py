"""Native shared Gateway host: trusted M2M identity, Control-owned SDK budgets and durable usage.

All authority comes from the immutable approved platform artifact. Request bodies
cannot choose an application, ledger, table, price, factory or credential.
"""

from __future__ import annotations

import base64
import contextlib
import copy
import hashlib
import json
import logging
import os
import re
import sys
import urllib.parse
from datetime import UTC, datetime, timedelta
from decimal import Decimal
from functools import lru_cache
from types import SimpleNamespace

from agentic_harness.control_plane.routing.resilience.fleet import budget_caps
from agentic_harness.core.control_bundle import (
    BreachAction,
    BudgetLevel,
    BudgetRule,
    model_request_schema,
)
from agentic_harness.core.refusals import ERROR_TABLE_DOC, REFUSAL_CATALOGUE, RefusalCode
from agentic_harness.governance.finops import (
    BudgetContention,
    BudgetGuard,
    BudgetLimit,
    BudgetPolicy,
    CostEstimate,
    DynamoDBBudgetLedger,
    FinOpsController,
    InMemoryUsageSink,
    UsageEvent,
)
from agentic_harness.governance.finops.integrations.gateway import (
    GatewayAdmission,
    GatewayFinOpsInterceptor,
    GatewayReservationSpec,
    GatewaySettlementOutcome,
    deny_protocol,
    event_protocol,
    parse_response,
    provider_usage,
)
from agentic_harness.governance.finops.retention import (
    PERSISTENT_STORAGE_RETENTION_VERSION,
    validate_persistent_storage_retention,
)
from agentic_harness.governance.guardrails.managed.bedrock import (
    apply_guardrail,
    guardrail_intervened,
)
from agentic_harness.shared.identity.authentication.cognito import cognito_pool

# The verified user and client AIGP asserts to an AgentCore Runtime target (DR18), over any caller-sent value: the
# interceptor's headers win over the caller's (gateway-headers.html "Header precedence").
from agentic_harness.shared.identity.delegation.propagation import (
    POLICY_SESSION_HEADER,
    RUNTIME_CLIENT_ID_HEADER,
    RUNTIME_JOB_ID_HEADER,
    RUNTIME_USER_ID_HEADER,
)
from agentic_harness.shared.identity.propagation import AGENTCORE_WAT_HEADER
from agentic_harness.shared.observability.integrations.opentelemetry.propagation import (
    valid_traceparent,
)
from aigp_console_api.budgets import LEVEL_SCOPES, five_level_policy
from aigp_console_api.onboarding.canonical import content_digest, parse_finite_json
from aigp_console_api.providers.aws.consumer_projection import (
    ConsumerObservation,
    CostPayload,
    MetricPayload,
    TracePayload,
)
from aigp_console_api.providers.aws.custom_interceptors import (
    CHAIN_MARGIN_MS,
    AwsLambdaInvoker,
    ChainDenied,
    CustomInterceptorChain,
)
from aigp_console_api.providers.aws.observation_outbox import DynamoDBObservationOutboxCorrelation
from aigp_console_api.providers.aws.override_reader import OverridesStale
from aigp_console_api.providers.aws.shared_gateway_configuration import (
    SETTLEMENT_LEASE_SECONDS,
    SharedGatewayConfiguration,
    client_configuration_digest,
    client_versions,
)
from aigp_console_api.providers.aws.shared_gateway_receipts import actual_amount, validate_value

MAX_BODY = 1024 * 1024
# shortcut: larger answers are not cached, so their client retry is RESPONSE_WITHHELD; raise if needed.
RESULT_CACHE_MAX_BYTES = 64 * 1024
CACHE_FIELDS = frozenset({"cached_response", "cached_until"})
# The fields that make a native route the same request; a Gateway retry may differ only in timing.
ROUTE_IDENTITY = ("client_id", "binding", "method", "rpc_id_digest", "tool_name", "configuration_digest",
                  "spoke_ref", "client_rpc_ref", "request_body_digest")
LOGGER = logging.getLogger(__name__)


class Refusal(Exception):
    """An AIGP-decided refusal with its catalogue code and HTTP status."""

    def __init__(self, code, reason, status_code):
        super().__init__(reason)
        self.code, self.reason, self.status_code = RefusalCode(code), reason, status_code


def annotate_refusal(result, *, request_id, traceparent, reason=None):
    """Add request ID, traceparent, short reason and docs link to an AIGP JSON-RPC refusal."""
    response = result.get("mcp", {}).get("transformedGatewayResponse")
    error = response.get("body", {}).get("error") if isinstance(response, dict) else None
    if isinstance(error, dict) and error.get("code") == -32002:
        entry = REFUSAL_CATALOGUE.get(error.get("message"))
        error["data"] = {"reason": entry.reason if entry else (reason or error.get("message")),
                         "docs_link": entry.docs_link if entry else ERROR_TABLE_DOC + "#aigp-refusals",
                         "request_id": request_id, "traceparent": traceparent}
    return result


def _native_rpc_id(event):
    """The caller's JSON-RPC id from the native request, or None; never raises (used only to address a refusal)."""
    try:
        body = event["mcp"]["gatewayRequest"]["body"]
        value = _json(body)["id"]
        _rpc_id(value)  # the same bounds as an admitted id
        return value
    except Exception:
        return None


def refuse(code, *, body, request_id, traceparent, reason, status_code, protocol="mcp"):
    """Return a protocol denial annotated with the refusal code and reason."""
    return annotate_refusal(
        deny_protocol(protocol, request_body=body, reason=reason, error_code=str(code), status_code=status_code),
        request_id=request_id, traceparent=traceparent)


# HTTP-class traffic (no Gateway protocol type): AgentCore Runtime targets on /{target}/invocations and inference
# targets on /inference/... The interceptor event carries an "http" key and base64 bodies
# (https://docs.aws.amazon.com/bedrock-agentcore/latest/devguide/gateway-interceptors-types.html).
HTTP_RUNTIME = re.compile(r"/([0-9a-zA-Z][-0-9a-zA-Z]{0,99})/invocations")
# The Gateway may hand the interceptor the inference path with or without its /inference prefix (np 2026-11-12:
# the agent's /inference/model/{model}/invoke call was refused "route is unapproved").
HTTP_INFERENCE = re.compile(r"(?:/inference)?/(?:model/([^/]{1,256})/[a-z-]{1,64}|v1/[a-z/]{1,64})")
HTTP_METHODS = {"a2a": "http/invocations", "model": "http/inference"}


def is_http(route):
    """True when the route is an HTTP route."""
    return str(route.get("method", "")).startswith("http/")


def http_route(path, body):
    """(route kind, approved route name) of an HTTP Gateway path: a Runtime target name or a model ID."""
    runtime = HTTP_RUNTIME.fullmatch(path) if isinstance(path, str) else None
    if runtime:
        return "a2a", runtime.group(1)
    inference = HTTP_INFERENCE.fullmatch(path) if isinstance(path, str) else None
    if inference:
        # The SDK URL-encodes the model ID in the path (urllib.parse.quote(model, safe="")).
        model = urllib.parse.unquote(inference.group(1)) if inference.group(1) else body.get("model")
        if isinstance(model, str) and model:
            return "model", model
    raise ValueError(f"HTTP Gateway route is unapproved: {str(path)[:200]!r}")


def _encode(body):
    return base64.b64encode(json.dumps(body, separators=(",", ":"), allow_nan=False).encode()).decode("ascii")


def native_error(event):
    """A native non-2xx or JSON-RPC error response; AIGP passes it through unchanged."""
    if not isinstance(event, dict):
        return False
    protocol = "http" if isinstance(event.get("http"), dict) else "mcp"
    response = (event.get(protocol) or {}).get("gatewayResponse")
    if not isinstance(response, dict):
        return False
    status = response.get("statusCode")
    if isinstance(status, int) and not 200 <= status < 300:
        return True
    if protocol == "http":
        return False  # an HTTP target's error is its status code; the base64 body is the target's own
    body = response.get("body")
    if isinstance(body, str):
        try:
            body = json.loads(body)
        except ValueError:
            return False
    return isinstance(body, dict) and "error" in body


def _traceparent(headers):
    if not isinstance(headers, dict):
        return None
    values = [value for key, value in headers.items() if isinstance(key, str) and key.lower() == "traceparent"]
    return valid_traceparent(values[0]) if len(values) == 1 else None


def _emit_poll_age(age):
    # CloudWatch embedded metric format; the poll-age alarm reads this metric.
    sys.stdout.write(json.dumps({
        "_aws": {"Timestamp": int(datetime.now(UTC).timestamp() * 1000), "CloudWatchMetrics": [{
            "Namespace": "AIGP/SharedGateway", "Dimensions": [[]],
            "Metrics": [{"Name": "OverridePollAgeSeconds", "Unit": "Seconds"}]}]},
        "OverridePollAgeSeconds": age}) + "\n")


def _native_request_id(context):
    custom = getattr(getattr(context, "client_context", None), "custom", None)
    value = custom.get("REQUEST_ID") if isinstance(custom, dict) else None
    if not isinstance(value, str) or not 1 <= len(value) <= 256 \
            or any(ord(char) <= 32 or ord(char) == 127 for char in value):
        raise ValueError("Native Gateway request identity is required")
    return value


def _json(value, *, encoded=False):
    if isinstance(value, dict):
        raw = json.dumps(value, allow_nan=False).encode()
    elif isinstance(value, str):
        raw = base64.b64decode(value, validate=True) if encoded else value.encode()
    else:
        raise ValueError("Gateway requires a JSON object envelope")
    return parse_finite_json(raw, maximum_bytes=MAX_BODY)


def _rpc_id(value):
    if isinstance(value, str) and 0 < len(value) <= 128:
        return content_digest({"id": value})
    if type(value) is int and -(2**53) < value < 2**53:
        return content_digest({"id": value})
    raise ValueError("JSON-RPC identifier must be a bounded string or integer")


def _digest(value):
    if not isinstance(value, str) or len(value) != 71 or not value.startswith("sha256:") \
            or any(char not in "0123456789abcdef" for char in value[7:]):
        raise ValueError("An exact SHA256 digest is required")
    return value


def client_rpc_ref(client_id, rpc_id_digest):
    """Content-free exact lookup; the verified machine client supplies scope."""
    if not isinstance(client_id, str) or not 1 <= len(client_id) <= 128 \
            or any(ord(char) <= 32 or ord(char) >= 127 for char in client_id):
        raise ValueError("An exact machine client is required")
    return "client-rpc:" + hashlib.sha256(
        (client_id + "\0" + _digest(rpc_id_digest)).encode()).hexdigest()


class DynamoDBClientRpcCorrelation:
    """Immutable producer-owned alias in the application's correlation table.

    Consumers may read this alias, but may only write their separate acceptance
    marker keys. A lost HTTP response never needs a scan or a time-based match.
    New aliases retain their immutable identity without physical expiry.
    Logical SDK request deadlines and observation freshness stay independent.
    Legacy aliases keep their bounded TTL read contract; this adapter does not
    migrate them, delete a claim or authorize another paid dispatch.
    """

    def __init__(self, table, client, configuration_digest, *, now=None):
        self.table, self.client = table, client
        self.digest = _digest(configuration_digest)
        self.now = now or (lambda: datetime.now(UTC))

    def _validate(self, row, rpc_id_digest, request_body_digest=None):
        """``request_body_digest=None`` accepts the row's own digest; the caller compares it."""
        client = self.client
        if request_body_digest is None and isinstance(row, dict):
            request_body_digest = row.get("request_body_digest")
        expected = {
            "request_id": client_rpc_ref(client.client_id, rpc_id_digest),
            "entity_type": "gateway-client-rpc-correlation", "schema_version": 1,
            "client_id": client.client_id, "application_ref": client.application_ref,
            "environment": client.environment, "scope_ref": client.scope_ref,
            "configuration_digest": self.digest, "rpc_id_digest": _digest(rpc_id_digest),
            "request_body_digest": _digest(request_body_digest),
        }
        required = set(expected) | {"native_request_id", "method", "tool_name"}
        cache = set(row) & CACHE_FIELDS if isinstance(row, dict) else set()
        if cache not in (set(), CACHE_FIELDS) or not isinstance(row, dict) or set(row) - cache not in (
                required | {"ttl"}, required | {"storage_retention_version"}) \
                or any(row.get(key) != value for key, value in expected.items()) \
                or type(row["schema_version"]) not in (int, Decimal):
            raise ValueError("Client RPC correlation differs from its approved exact scope")
        identity = row["native_request_id"]
        if not isinstance(identity, str) or not 1 <= len(identity) <= 256 \
                or any(ord(char) <= 32 or ord(char) == 127 for char in identity):
            raise ValueError("Client RPC correlation requires its native request identity")
        if "storage_retention_version" in row:
            validate_persistent_storage_retention(row)
        else:
            ttl = row["ttl"]
            if isinstance(ttl, bool) or not isinstance(ttl, (int, Decimal)) \
                    or (isinstance(ttl, Decimal) and (not ttl.is_finite() or ttl != ttl.to_integral_value())) \
                    or not self.now().timestamp() < ttl <= self.now().timestamp() + 86400 + 3600:
                raise ValueError("Client RPC correlation has expired or invalid storage retention")
        if cache:
            until, cached = row["cached_until"], row["cached_response"]
            if isinstance(until, bool) or not isinstance(until, (int, Decimal)) \
                    or (isinstance(until, Decimal) and (not until.is_finite() or until != until.to_integral_value())) \
                    or not isinstance(cached, str) or len(cached.encode()) > RESULT_CACHE_MAX_BYTES:
                raise ValueError("Client RPC correlation has an invalid cached result")
        if not isinstance(row["method"], str) or not isinstance(row["tool_name"], str):
            raise ValueError("Client RPC correlation requires a closed operation")
        if row["method"] == "tools/call":
            if row["tool_name"] not in {tool.name for tool in client.tools}:
                raise ValueError("Client RPC correlation belongs to an unapproved tool")
        elif row["method"] not in {"initialize", "tools/list", "ping"} or row["tool_name"] != "":
            raise ValueError("Client RPC correlation has an unapproved operation")
        return row

    def get(self, rpc_id_digest, request_body_digest=None):
        """Return the correlation row for a client RPC ID, checking the request digest when given."""
        key = {"request_id": client_rpc_ref(self.client.client_id, rpc_id_digest)}
        row = self.table.get_item(Key=key, ConsistentRead=True).get("Item")
        return None if row is None else self._validate(row, rpc_id_digest, request_body_digest)

    def cached_result(self, row):
        """The settled answer cached on a validated alias row (G-2), or ``None`` when absent or expired."""
        if "cached_response" not in row or not self.now().timestamp() < row["cached_until"]:
            return None
        return parse_finite_json(row["cached_response"].encode(), maximum_bytes=RESULT_CACHE_MAX_BYTES)

    def store_result(self, native_id, route, body, ttl_seconds):
        """Cache the answer once on the alias of the request that produced it; False when too large."""
        raw = json.dumps(body, sort_keys=True, separators=(",", ":"), allow_nan=False)
        if len(raw.encode()) > RESULT_CACHE_MAX_BYTES:
            return False
        self.table.update_item(
            Key={"request_id": client_rpc_ref(self.client.client_id, route["rpc_id_digest"])},
            UpdateExpression="SET cached_response = :body, cached_until = :until",
            ConditionExpression="native_request_id = :native AND request_body_digest = :digest"
                                " AND attribute_not_exists(cached_response)",
            ExpressionAttributeValues={":body": raw, ":native": native_id,
                                       ":digest": _digest(route["request_body_digest"]),
                                       ":until": int(self.now().timestamp()) + ttl_seconds})
        return True

    def claim(self, native_id, route, ttl_seconds):
        """Claim a client RPC ID for a native request; the TTL must be 60 to 3600 seconds."""
        if type(ttl_seconds) is not int or not 60 <= ttl_seconds <= 3600:
            raise ValueError("Client RPC correlation requires a bounded approved request timeout")
        client = self.client
        row = {
            "request_id": client_rpc_ref(client.client_id, route["rpc_id_digest"]),
            "entity_type": "gateway-client-rpc-correlation", "schema_version": 1,
            "native_request_id": native_id, "client_id": client.client_id,
            "application_ref": client.application_ref, "environment": client.environment,
            "scope_ref": client.scope_ref, "configuration_digest": self.digest,
            "rpc_id_digest": route["rpc_id_digest"], "request_body_digest": route["request_body_digest"],
            "method": route["method"], "tool_name": route["tool_name"],
            "storage_retention_version": PERSISTENT_STORAGE_RETENTION_VERSION,
        }
        self._validate(row, route["rpc_id_digest"], route["request_body_digest"])
        try:
            self.table.put_item(Item=row, ConditionExpression="attribute_not_exists(request_id)")
        except Exception as error:
            if getattr(error, "response", {}).get("Error", {}).get("Code") != "ConditionalCheckFailedException":
                raise
            existing = self.get(route["rpc_id_digest"], route["request_body_digest"])
            retention = {"ttl", "storage_retention_version", *CACHE_FIELDS}
            if existing is None or {key: value for key, value in existing.items() if key not in retention} != {
                    key: value for key, value in row.items() if key not in retention}:
                raise ValueError("An immutable client RPC identity cannot bind another native request") from None
        return row["request_id"]


# CTL-7: the session is AgentCore's own policy session. The Gateway format-checks the header and
# binds it to the authenticated principal; the hold key also carries the verified client ID.
POLICY_SESSION_ID = re.compile(r"[A-Za-z0-9-]{1,128}")
AIGP_ARGUMENT = "_aigp"  # the identity envelope the interceptor adds to a Lambda tool's arguments


class CognitoMachineVerifier:
    """Reverify RS256 signatures and Cognito access-token claims.

    Cognito access tokens carry no aud: their audience is client_id, checked here against the approved
    clients (token catalog gateway-machine-access-token), so verify_aud stays off without skipping audience.
    """

    def __init__(self, issuer, *, allowed_clients, jwks=None, now=None):
        import jwt
        self.issuer = issuer
        self.allowed_clients = frozenset(allowed_clients)
        if not self.allowed_clients:
            raise ValueError("Machine token verification requires the approved clients")
        self.now = now or (lambda: datetime.now(UTC))
        self.jwks = jwks or jwt.PyJWKClient(
            issuer + "/.well-known/jwks.json", cache_keys=True, max_cached_keys=16,
            cache_jwk_set=True, lifespan=300, timeout=3)

    def verify(self, headers):
        """Verify the machine bearer token in the Gateway headers and return its claims."""
        import jwt
        if not isinstance(headers, dict) or len(headers) > 64:
            raise ValueError("Gateway headers are invalid")
        lowered = {}
        for key, value in headers.items():
            if not isinstance(key, str) or not isinstance(value, str) or len(value) > 16384 \
                    or key.lower() in lowered:
                raise ValueError("Gateway headers are ambiguous")
            lowered[key.lower()] = value
        authorization = lowered.get("authorization", "")
        if not authorization.startswith("Bearer ") or len(authorization) > 16384:
            raise ValueError("A machine access token is required")
        token = authorization[7:]
        try:
            header = jwt.get_unverified_header(token)
            if header.get("alg") != "RS256" or not isinstance(header.get("kid"), str) \
                    or len(header["kid"]) > 256 or set(header) - {"alg", "kid", "typ"}:
                raise ValueError("Token signing header is unapproved")
            key = self.jwks.get_signing_key_from_jwt(token).key
            claims = jwt.decode(
                token, key, algorithms=["RS256"], issuer=self.issuer,
                options={"verify_aud": False, "require": ["iss", "exp", "iat", "client_id", "token_use", "scope"]})
            stamp = self.now().timestamp()
            if claims.get("token_use") != "access" or type(claims.get("exp")) is not int \
                    or type(claims.get("iat")) is not int or not claims["iat"] <= stamp < claims["exp"] \
                    or claims["exp"] - claims["iat"] > 86400 \
                    or not isinstance(claims.get("client_id"), str) \
                    or claims["client_id"] not in self.allowed_clients \
                    or not isinstance(claims.get("scope"), str):
                raise ValueError("Token claims are invalid")
            scopes = claims["scope"].split()
            if not scopes or len(scopes) != len(set(scopes)) or len(scopes) > 16:
                raise ValueError("Token scopes are ambiguous")
            session = lowered.get(POLICY_SESSION_HEADER)
            if session is not None and POLICY_SESSION_ID.fullmatch(session) is None:
                raise ValueError("Policy session ID is invalid")
            subject = claims.get("sub", claims["client_id"])
            if not isinstance(subject, str) or not 0 < len(subject) <= 128:
                raise ValueError("Token subject is invalid")
            return claims["client_id"], frozenset(scopes), \
                session and f"runtime-session:{claims['client_id']}:{session}", \
                f"cognito:{cognito_pool(self.issuer).pool_id}:{subject}"
        except Exception:
            raise ValueError("Machine token verification failed") from None


class DynamoDBGatewayRouting:
    """Persistent native identity lookup with no paid-request replay cleanup.

    Each row carries the per-client config version its request was admitted
    under; the host decides whether that version may still settle (G-11).
    """

    def __init__(self, table, *, now=None):
        self.table = table
        self.now = now or (lambda: datetime.now(UTC))

    def claim(self, request_id, document, ttl_seconds):
        """Claim a native request ID for a routing document; the TTL must be 60 to 3600 seconds."""
        if type(ttl_seconds) is not int or not 60 <= ttl_seconds <= 3600:
            raise ValueError("Native routing requires a bounded approved request timeout")
        if "ttl" in document or "storage_retention_version" in document:
            raise ValueError("Native routing storage policy cannot come from its request")
        _digest(document.get("configuration_digest"))
        document = dict(document, request_id=request_id,
                        status="pending", storage_retention_version=PERSISTENT_STORAGE_RETENTION_VERSION)
        try:
            self.table.put_item(Item=document, ConditionExpression="attribute_not_exists(request_id)")
            return True
        except Exception as error:
            if getattr(error, "response", {}).get("Error", {}).get("Code") != "ConditionalCheckFailedException":
                raise
        # G-1: a Gateway retry of the same request within its timeout continues; anything else is a replay.
        existing = self.get(request_id)
        return existing is not None and all(existing.get(key) == document.get(key) for key in ROUTE_IDENTITY) \
            and self.now() < datetime.fromisoformat(existing["started_at"]) + timedelta(seconds=ttl_seconds)

    def admitted(self, request_id, digest):
        """Idempotent: a Gateway retry of an admitted request finds it admitted."""
        self.table.update_item(
            Key={"request_id": request_id}, UpdateExpression="SET #status = :admitted",
            ConditionExpression="configuration_digest = :digest AND #status IN (:pending, :admitted)",
            ExpressionAttributeNames={"#status": "status"},
            ExpressionAttributeValues={":digest": digest, ":pending": "pending", ":admitted": "admitted"})

    def get(self, request_id):
        """Return the pending or admitted route, or ``None`` when AIGP never claimed it."""
        row = self.table.get_item(Key={"request_id": request_id}, ConsistentRead=True).get("Item")
        if row is None:
            return None
        required = {"request_id", "configuration_digest", "status", "client_id", "method",
                    "rpc_id_digest", "tool_name", "started_at"}
        linkage = {"client_rpc_ref", "request_body_digest"}
        retention = {"ttl", "storage_retention_version"}
        optional = {"settlement_at", "outcome", "spoke_ref", "traceparent", "binding"}  # binding: absent before T8.3
        if not isinstance(row, dict) or set(row) - (required | optional | linkage | retention) or not required <= set(row) \
                or row["request_id"] != request_id or not isinstance(row["configuration_digest"], str) \
                or row["status"] not in {"pending", "admitted"} or len(set(row) & retention) != 1:
            raise ValueError("An exact native request route is required")
        if "storage_retention_version" in row:
            validate_persistent_storage_retention(row)
        else:
            ttl = row["ttl"]
            if isinstance(ttl, bool) or not isinstance(ttl, (int, Decimal)) \
                    or (isinstance(ttl, Decimal) and (not ttl.is_finite() or ttl != ttl.to_integral_value())) \
                    or ttl <= self.now().timestamp():
                raise ValueError("An admitted exact native request route is required")
        if set(row) & linkage and (not linkage <= set(row)
                or row["client_rpc_ref"] != client_rpc_ref(row["client_id"], row["rpc_id_digest"])):
            raise ValueError("Native routing has incomplete or conflicting client RPC linkage")
        if "request_body_digest" in row:
            _digest(row["request_body_digest"])
        return row

    def settlement_time(self, request_id, digest):
        """Set the settlement time once for an admitted request and return it."""
        stamp = self.now().isoformat()
        self.table.update_item(
            Key={"request_id": request_id},
            UpdateExpression="SET settlement_at = if_not_exists(settlement_at, :stamp)",
            ConditionExpression="configuration_digest = :digest AND #status = :admitted",
            ExpressionAttributeNames={"#status": "status"},
            ExpressionAttributeValues={":stamp": stamp, ":digest": digest, ":admitted": "admitted"})
        return datetime.fromisoformat(self.get(request_id)["settlement_at"])

    def mark_outcome_unknown(self, request_id, digest):
        """An error after dispatch: the tool or model may have run (full hold kept)."""
        self.table.update_item(
            Key={"request_id": request_id}, UpdateExpression="SET outcome = :unknown",
            ConditionExpression="configuration_digest = :digest AND #status = :admitted",
            ExpressionAttributeNames={"#status": "status"},
            ExpressionAttributeValues={":unknown": "outcome_unknown", ":digest": digest, ":admitted": "admitted"})


class BoundCorrelation:
    """Annotate real SDK reservations without copying its journal implementation."""

    def __init__(self, delegate, *, observe=False):
        self.delegate, self.observe = delegate, observe

    def __getattr__(self, name):
        return getattr(self.delegate, name)

    def mark_settled(self, request_id, **kwargs):
        # A projected answer settles with its observation outbox row in one transaction.
        """Mark the request settled, with an observation when this binding observes."""
        mark = self.delegate.mark_settled_with_observation if self.observe else self.delegate.mark_settled
        return mark(request_id, **kwargs)

    def put_if_absent(self, request_id, document, *, ttl_seconds):
        """Write the routing document with this binding's metadata if the request is new."""
        document = copy.deepcopy(document)
        metadata = document["metadata"]
        components = {item["component_ref"]: item for item in metadata["components"]}
        seen = set()
        for reservation in document["reservations"]:
            key = reservation["allocation"]["contract_ref"]
            if key not in components or key in seen \
                    or reservation["estimate"]["rate_card_version"] != components[key]["price_version"] \
                    or reservation["amount"] != components[key]["maximum_amount_usd"]:
                raise ValueError("SDK reservation does not match its approved monetary component")
            components[key]["reservation_id"] = reservation["reservation_id"]
            seen.add(key)
        if seen != set(components):
            raise ValueError("Every monetary component requires a real SDK reservation")
        return self.delegate.put_if_absent(request_id, document, ttl_seconds=ttl_seconds)


class DynamoDBObservationWriter:
    """Idempotent projection of SDK outbox facts, never a second money ledger."""

    def __init__(self, table, binding, *, retention_seconds=30 * 86400):
        from aigp_console_api.providers.aws.consumer_projection import (
            validate_observation_retention,
        )

        self.table, self.binding = table, binding
        self.retention_seconds = validate_observation_retention(retention_seconds)

    def put(self, observation):
        """Write a validated consumer observation for this binding."""
        observation = ConsumerObservation.model_validate(observation)
        binding = self.binding
        if (observation.application_ref, observation.environment, observation.scope_ref) != (
                binding.application_ref, binding.environment, binding.scope_ref) \
                or observation.resource_ref not in binding.resource_refs \
                or observation.source not in binding.permitted_sources:
            raise ValueError("Observation is outside its approved exact partition")
        encoded = json.loads(observation.model_dump_json(), parse_float=Decimal)
        item = {binding.partition_key_name: binding.partition_value,
                binding.sort_key_name: observation.event_ref,
                **encoded, "ttl": int(observation.observed_at.timestamp()) + self.retention_seconds}
        try:
            self.table.put_item(
                Item=item,
                ConditionExpression="attribute_not_exists(#pk)",
                ExpressionAttributeNames={"#pk": binding.partition_key_name})
        except Exception as error:
            if getattr(error, "response", {}).get("Error", {}).get("Code") != "ConditionalCheckFailedException":
                raise ValueError("Immutable observation projection is unavailable") from None
            existing = self.table.get_item(
                Key={binding.partition_key_name: binding.partition_value, binding.sort_key_name: observation.event_ref},
                ConsistentRead=True).get("Item")
            if existing != item:
                # A retained legacy row can have the old freshness TTL. Its
                # immutable observation bytes still agree; do not rewrite facts
                # or claim its old deletion policy was extended by this retry.
                legacy = dict(existing) if isinstance(existing, dict) else {}
                if (legacy.pop("ttl", None) != int(observation.expires_at.timestamp())
                        or legacy != {key: value for key, value in item.items() if key != "ttl"}):
                    raise ValueError("Immutable observation projection conflicts") from None


class DynamoDBUsageReader:
    """Read immutable SDK v1 outbox events from the exact application table."""

    def __init__(self, table):
        self.table = table

    def get(self, event_id):
        """Return the usage outbox row for an event ID."""
        digest = hashlib.sha256(event_id.encode()).hexdigest()
        key = {"pk": "usage-outbox#v1#" + digest, "sk": "event"}
        item = self.table.get_item(Key=key, ConsistentRead=True).get("Item")
        if item is None:
            return None
        if any(item.get(name) != value for name, value in key.items()) \
                or item.get("entity_type") != "usage-outbox" or item.get("schema_version") != 1 \
                or item.get("event_id") != event_id or not isinstance(item.get("event_json"), str):
            raise ValueError("SDK outbox read-back does not match its immutable event identity")
        event = UsageEvent.model_validate_json(item["event_json"])
        if event.event_id != event_id:
            raise ValueError("SDK outbox event content identity is invalid")
        return event


def capped(control, use_case, limit):
    """A live budget cap (overrides channel) as the client's use-case rule: the lower limit, and it always refuses.
    It only ever tightens: the Control rule's lower limit wins, and its scope is kept (a mismatch is still refused)."""
    prior = next((rule for rule in control.budgets if rule.level is BudgetLevel.USE_CASE), None)
    rule = BudgetRule(level=BudgetLevel.USE_CASE, scope_ref=prior.scope_ref if prior else use_case,
                      limit_usd=min(limit, prior.limit_usd) if prior else limit, breach_action=BreachAction.REFUSE)
    others = tuple(item for item in control.budgets if item.level is not BudgetLevel.USE_CASE)
    return control.model_copy(update={"budgets": (*others, rule)})


class SharedGatewayHost:
    """The shared Gateway interceptor: request and response hooks and expiry reconciliation."""
    def __init__(self, configuration, *, verifier, routing, ledgers, correlations, head, overrides, pin=None,
                 projections=None, usage_readers=None, rpc_aliases=None, observations=None,
                 guardrail_client=None, chain=None, now=None):
        # Revalidate even a model_copy-modified approved object.
        self.configuration = SharedGatewayConfiguration.model_validate(
            configuration.model_dump(mode="json") if isinstance(configuration, SharedGatewayConfiguration) else configuration)
        self.digest = content_digest(self.configuration.model_dump(mode="json"))
        # Every binding by its key (T8.3, SharedGatewayConfiguration.binding_key); port maps may name a binding by any
        # key binding() resolves.
        self.key = self.configuration.binding_key
        self.clients = {self.key(client): client for client in self.configuration.clients}
        ledgers, correlations = self._by_binding(ledgers), self._by_binding(correlations)
        projections, usage_readers = self._by_binding(projections), self._by_binding(usage_readers)
        rpc_aliases = None if rpc_aliases is None else self._by_binding(rpc_aliases)
        # Every verified identity -> its bindings: the binding client (the Console client may sit in several, picked by
        # route) and its Runtime agent's own client (one binding).
        self.identities = {}
        for client in self.configuration.clients:
            for client_id in filter(None, (client.client_id, getattr(client.agent_client, "client_id", None))):
                self.identities.setdefault(client_id, []).append(client)
        self.client_digests = {self.key(client): client_configuration_digest(self.configuration, client)
                               for client in self.configuration.clients}
        self._enforced, self._versions = None, {}
        # AppConfig readers: per-client version head and the override document.
        self.head, self.overrides = head, overrides
        # DR24 A5: the (key, version, sha256) this host's configuration was loaded from; None in unit hosts.
        self.pin = pin
        self.verifier, self.routing = verifier, routing
        self.ledgers, self.correlations = ledgers, correlations
        if set(ledgers) != set(self.clients) or set(correlations) != set(self.clients) \
                or any(not callable(getattr(ledger, "commit_with_usage", None)) for ledger in ledgers.values()):
            raise ValueError("Every client requires its own atomic SDK ledger/outbox and correlation port")
        self.projections = projections
        self.observations, self.guardrail_client, self.chain = observations, guardrail_client, chain
        if self.projections and not callable(observations):
            raise ValueError("Projected clients require the after-answer observation queue")
        if any(not callable(getattr(correlations.get(name), method, None)) for name in self.projections
               for method in ("mark_settled_with_observation", "pending_observations", "observed")):
            raise ValueError("Projected clients require the durable observation outbox")
        self.usage_readers = usage_readers
        self.rpc_aliases = rpc_aliases or {}
        if rpc_aliases is not None and (set(rpc_aliases) != set(self.clients)
                or any(not callable(getattr(alias, "claim", None)) for alias in rpc_aliases.values())):
            raise ValueError("Every client requires its exact immutable RPC correlation port")
        self.now = now or (lambda: datetime.now(UTC))

    def _by_binding(self, ports):
        if not ports:
            return {}
        bound = {key: self.configuration.binding(key) for key in ports}
        if None in bound.values() or len({self.key(client) for client in bound.values()}) != len(bound):
            raise ValueError("Every port must name exactly one approved binding")
        return {self.key(bound[key]): port for key, port in ports.items()}

    def _bound(self, record):
        """The binding a route record or observation message names; a pre-T8.3 record names it by client ID."""
        client = self.configuration.binding(record.get("binding", record.get("client_id")))
        if client is None:
            raise ValueError("The record names no approved binding")
        return client

    def _control(self, head, client):
        """The head's control for a binding; a head the outbox wrote before T8.3 keys it by client ID."""
        return next((control for key, control in head.clients.items()
                     if self.configuration.binding(key) is client), None)

    def _request(self, event, context):
        native_id = _native_request_id(context)
        if event_protocol(event) == "http":
            return self._http_request(event, native_id)
        request = event["mcp"].get("gatewayRequest")
        if not isinstance(request, dict):
            raise ValueError("Native Gateway request is missing")
        pick, session_ref, hop = self._identify(request.get("headers"))
        body = _json(request.get("body"))
        if not isinstance(body, dict) or body.get("jsonrpc") != "2.0" \
                or set(body) - {"jsonrpc", "id", "method", "params"}:
            raise ValueError("MCP request envelope is invalid")
        method = body.get("method")
        identifier = _rpc_id(body.get("id")) if method != "notifications/initialized" else None
        request_body_digest = content_digest(body)
        tool = None
        params = body.get("params")
        client, tools = pick(params.get("name") if method == "tools/call" and isinstance(params, dict) else None)
        client_id = client.client_id  # the binding's client: correlations and RPC aliases are per binding table
        if method == "tools/call":
            if not isinstance(params, dict) or set(params) != {"name", "arguments"}:
                raise ValueError("Tool invocation requires its exact declared arguments")
            tool = next((item for item in tools if item.name == params["name"]), None)
            if tool is None or request.get("targetId") not in (None, tool.target_id):
                raise ValueError("Tool route is outside the approved application boundary")
            params = copy.deepcopy(params)
            body["params"] = params
            if not isinstance(params["arguments"], dict):
                raise ValueError("Tool arguments must be a closed object")
            for key, schema in tool.metadata_schema_by_argument.items():
                if key in params["arguments"]:
                    validate_value(params["arguments"].pop(key), schema)
            validate_value(params["arguments"], tool.argument_schema)
        elif method == "initialize":
            params = body.get("params")
            if not isinstance(params, dict) or set(params) != {"protocolVersion", "capabilities", "clientInfo"} \
                    or not isinstance(params["protocolVersion"], str) or len(params["protocolVersion"]) > 32 \
                    or params["capabilities"] != {} or not isinstance(params["clientInfo"], dict) \
                    or set(params["clientInfo"]) != {"name", "version"} \
                    or any(not isinstance(value, str) or not 0 < len(value) <= 128 for value in params["clientInfo"].values()):
                raise ValueError("MCP initialization must use the approved closed capability contract")
        elif method in {"tools/list", "ping", "notifications/initialized"}:
            if body.get("params", {}) != {} or (method == "notifications/initialized" and "id" in body):
                raise ValueError("Metadata invocation parameters are unapproved")
        else:
            raise ValueError("MCP operation is unapproved")
        canonical = copy.deepcopy(event)
        canonical["mcp"]["gatewayRequest"]["body"] = body
        canonical.pop("requestId", None)
        canonical.pop("request_id", None)
        context = SimpleNamespace(client_context=SimpleNamespace(custom={"REQUEST_ID": native_id}))
        route = {"client_id": client_id, "binding": self.key(client), "method": method, "rpc_id_digest": identifier or "",
                 "tool_name": tool.name if tool else "", "started_at": self.now().isoformat(),
                 "spoke_ref": client.spoke_ref}
        traceparent = _traceparent(request.get("headers"))
        if traceparent is not None:
            route["traceparent"] = traceparent
        if identifier is not None:
            route.update(client_rpc_ref=client_rpc_ref(client_id, identifier),
                         request_body_digest=request_body_digest)
        return native_id, client, tool, route, canonical, context, session_ref, hop

    def _identify(self, headers):
        """The approved binding a verified identity acts in and the routes that identity may call (exact scopes)."""
        client_id, scopes, session_ref, *principal = self.verifier.verify(headers)
        # Diagnostic only (the policy-session check reads the Gateway spans). Allowlisted: the session ID the caller
        # sent and whether a WAT header came with it, never the token itself.
        # verify refused ambiguous or non-dict headers
        lowered = {key.lower(): value for key, value in headers.items()} if isinstance(headers, dict) else {}
        hop = {"client_id": client_id}
        if POLICY_SESSION_HEADER in lowered:  # absent stays absent: a null would read as another session value
            hop[POLICY_SESSION_HEADER] = lowered[POLICY_SESSION_HEADER]
        if AGENTCORE_WAT_HEADER in lowered:
            hop[AGENTCORE_WAT_HEADER + "-present"] = True
        LOGGER.info("Gateway identity verified", extra=hop)
        bindings = [client for client in self.identities.get(client_id, ())
                    if scopes == frozenset(client.scopes_of(client_id))]
        if not bindings:
            raise Refusal(RefusalCode.ADMISSION_DENIED, "identity_or_scopes_unapproved", 403)

        def pick(name):
            """The one binding whose routes for this identity hold ``name`` (T8.3); the route names own the choice."""
            if len(bindings) == 1:
                return bindings[0], bindings[0].admitted_tools(client_id)
            found = [client for client in bindings if any(tool.name == name for tool in client.admitted_tools(client_id))]
            if len(found) != 1:
                raise ValueError("Route is outside the approved application boundary")
            return found[0], found[0].admitted_tools(client_id)
        trace = _traceparent(headers) if isinstance(headers, dict) else None
        # The verified identity of this hop, then what the caller sent for the conversation: never used to admit.
        hop_identity = {"user": principal[0] if principal else client_id, "client": client_id,
                        "session": lowered.get(POLICY_SESSION_HEADER), "job": lowered.get(RUNTIME_JOB_ID_HEADER.lower()),
                        "trace": trace}
        hop = {key: value for key, value in hop_identity.items() if value is not None}
        return pick, session_ref, hop

    def _http_request(self, event, native_id):
        """An HTTP-class call (Runtime or inference target): the same identity, scope, route, budget and
        session checks as MCP; the route is the path, the arguments the decoded body."""
        request = event["http"].get("gatewayRequest")
        if not isinstance(request, dict) or request.get("httpMethod") != "POST":
            raise ValueError("HTTP Gateway routes admit only a POST request")
        pick, session_ref, hop = self._identify(request.get("headers"))
        body = _json(request.get("body"), encoded=True)
        if not isinstance(body, dict):
            raise ValueError("HTTP request body must be a JSON object")
        kind, name = http_route(request.get("path"), body)
        client, tools = pick(name)
        client_id = client.client_id
        tool = next((item for item in tools if item.route_kind == kind and item.name == name), None)
        if tool is None:
            raise ValueError("HTTP route is outside the approved application boundary")
        arguments = copy.deepcopy(body)  # validated only: an HTTP body is forwarded as sent
        for key, schema in tool.metadata_schema_by_argument.items():
            if key in arguments:
                validate_value(arguments.pop(key), schema)
        validate_value(arguments, tool.argument_schema)
        canonical = copy.deepcopy(event)
        canonical.pop("requestId", None)
        canonical.pop("request_id", None)
        context = SimpleNamespace(client_context=SimpleNamespace(custom={"REQUEST_ID": native_id}))
        route = {"client_id": client_id, "binding": self.key(client), "method": HTTP_METHODS[kind], "rpc_id_digest": "",
                 "tool_name": tool.name, "started_at": self.now().isoformat(), "spoke_ref": client.spoke_ref}
        traceparent = _traceparent(request.get("headers"))
        if traceparent is not None:
            route["traceparent"] = traceparent
        return native_id, client, tool, route, canonical, context, session_ref, hop

    def _budget_policy(self, client, tool, control):
        """The Control-owned caps plus the five levels; every refusal here precedes any routing claim or hold."""
        caps = control.gateway_budget
        if caps is None:  # Control owns the budget: none on the enforced head admits nothing
            raise Refusal(RefusalCode.CONTROL_BUNDLE_INVALID, "gateway_budget_undefined", 409)
        policy = BudgetPolicy(
            ref=client.allocation.policy_ref, mode="enforce", currency="USD",
            single_request_limit=caps.single_request_limit_usd,
            required_scopes=tuple(dict.fromkeys(LEVEL_SCOPES[item.level] for item in caps.limits)),
            limits=tuple(BudgetLimit(scope=LEVEL_SCOPES[item.level], window=item.window, amount=item.amount_usd)
                         for item in caps.limits))
        if sum(c.maximum_amount for c in self._components(client, tool)) > policy.single_request_limit:
            raise Refusal(RefusalCode.ADMISSION_DENIED, "single_request_limit_exceeded", 403)
        if not control.budgets:
            return policy
        if any(rule.level is BudgetLevel.SESSION for rule in control.budgets):
            # CTL-7: the Runtime -> Gateway hop carries the policy session only inside the opaque WAT, never in the
            # caller-set header, so AIGP has no session key it can trust there. A SESSION budget is a native temporal
            # policy (Dogwood sum/count on the shared engine), never an AIGP hold; the bundle is refused as a whole.
            raise Refusal(RefusalCode.CONTROL_BUNDLE_INVALID, "session_budget_requires_temporal_policy", 409)
        subjects = {BudgetLevel.ACCOUNT: self.configuration.account_id, BudgetLevel.LOB: client.spoke_ref,
                    BudgetLevel.USE_CASE: client.allocation.use_case, BudgetLevel.AGENT: client.agent_ref}
        try:
            return five_level_policy(policy, control.budgets, subjects)
        except ValueError:
            raise Refusal(RefusalCode.CONTROL_BUNDLE_INVALID, "budget_rules_invalid", 409) from None

    def _components(self, client, tool):
        return (client.gateway_component, *(tool.components if tool else ()))

    def _current_versions(self, head):
        """Every client's version N under the head's enforced bundle; recomputed once per bundle."""
        if head.enforced != self._enforced:
            self._versions = client_versions(self.configuration, head.enforced)
            self._enforced = head.enforced
        return self._versions

    def _admit(self, client, tool):
        """Executor controls; every refusal here precedes any routing claim or hold."""
        try:
            head = self.head.current()
            control = self._control(head, client)
            overrides = self.overrides.current().overrides
        except OverridesStale:
            raise Refusal(RefusalCode.CONTROL_BUNDLE_INVALID, "control_state_stale", 503) from None
        finally:
            ages = [reader.poll_age_seconds() for reader in (self.head, self.overrides)]
            if None not in ages:
                _emit_poll_age(max(ages))
        pinned = head.approved_configuration
        if pinned is not None and self.pin is not None and (pinned.key, pinned.version, pinned.sha256) != self.pin:
            # A head that moved between configured_host and here: refuse, the next call builds the right host.
            raise Refusal(RefusalCode.CONTROL_BUNDLE_INVALID, "control_state_stale", 503)
        if control is None or control.binding != "verified":
            raise Refusal(RefusalCode.BINDING_QUARANTINED, "binding_not_verified", 403)
        # DR18: pause, "Revoke credential" and route disable are Cedar forbids on the policy engine
        # (policy_routes.PauseForbids); only the budget caps of the overrides document are read here.
        version = self._current_versions(head)[self.key(client)]
        if version not in control.versions:
            raise Refusal(RefusalCode.CONTROL_BUNDLE_INVALID, "client_version_mismatch", 409)
        caps = budget_caps(overrides, routing_scope=client.scope_ref, observed_at=self.now())
        if caps:
            control = capped(control, client.allocation.use_case, min(item.budget_limit_usd for item in caps))
        return control, version

    def _model_limits(self, tool, control, body, http):
        """T10.3: a model-route body meets the signed head's model request limits, their one owner (the route's
        argument_schema holds only the closed shape); a head without them admits no model call (fail closed)."""
        # shortcut: HTTP inference only, the one way host.py ships model routes; check MCP too if one ever ships.
        if tool is None or tool.route_kind != "model" or not http:
            return
        if control.model_request is None:
            raise Refusal(RefusalCode.CONTROL_BUNDLE_INVALID, "model_request_undefined", 409)
        arguments = copy.deepcopy(body)
        for key in tool.metadata_schema_by_argument:
            arguments.pop(key, None)
        try:
            validate_value(arguments, model_request_schema(control.model_request))
        except ValueError:
            raise Refusal(RefusalCode.ADMISSION_DENIED, "model_request_over_limits", 403) from None

    def _guard(self, client, tool, source, content, control=None):
        """``ApplyGuardrail`` on a model route with the bundle's versions; a no-op while the flag is off."""
        if tool is None or tool.route_kind != "model":
            return
        if control is None:
            try:
                control = self._control(self.head.current(), client)
            except OverridesStale:
                raise Refusal(RefusalCode.CONTROL_BUNDLE_INVALID, "control_state_stale", 503) from None
            if control is None:
                raise Refusal(RefusalCode.BINDING_QUARANTINED, "binding_not_verified", 403)
        if control.guardrails_required and not control.guardrails:  # CTL-9: on, but none defined
            raise Refusal(RefusalCode.CONTROL_BUNDLE_INVALID, "guardrail_required_undefined", 403)
        if control.guardrails and self.guardrail_client is None:
            raise ValueError("A Guardrail-enabled model route requires the bedrock-runtime client")
        if control.guardrails and callable(content):
            content = content()
        for guardrail in control.guardrails:
            result = apply_guardrail(
                guardrail.guardrail_identifier, guardrail.version, region=self.configuration.region,
                content=content, source=source, client_factory=lambda _region: self.guardrail_client,
                output_scope="INTERVENTIONS")
            if guardrail_intervened(result):
                raise Refusal(RefusalCode.GUARDRAIL_BLOCKED, "guardrail_" + source.lower(), 403)

    def _custom_chain(self, phase, client, route, native_id, body, context, control=None, revalidate=None):
        """The one hook point for registered custom interceptors (EXE-5); a no-op when Control lists none."""
        if control is None:
            try:
                control = self._control(self.head.current(), client)
            except OverridesStale:
                raise Refusal(RefusalCode.CONTROL_BUNDLE_INVALID, "control_state_stale", 503) from None
            if control is None:
                raise Refusal(RefusalCode.BINDING_QUARANTINED, "binding_not_verified", 403)
        if not any(entry.phase == phase for entry in control.interceptors):
            return body
        if callable(body):  # a response body is decoded only when a custom interceptor reads it
            body = body()
        if self.chain is None:
            raise ValueError("A client with custom interceptors requires the chain invoker")
        remaining = getattr(context, "get_remaining_time_in_millis", None)
        envelope = {"request_id": native_id, "client_id": client.client_id, "scope_ref": client.scope_ref,
                    "spoke_ref": client.spoke_ref, "use_case": client.allocation.use_case,
                    "method": route["method"], "tool_name": route["tool_name"],
                    "traceparent": route.get("traceparent")}
        try:
            return self.chain.run(phase, control.interceptors, envelope, body, revalidate=revalidate,
                                  budget_ms=remaining() - CHAIN_MARGIN_MS if callable(remaining) else None)
        except ChainDenied as denied:
            raise Refusal(RefusalCode.CUSTOM_INTERCEPTOR_DENIED, denied.reason, 403) from None

    def _interceptor(self, client, tool, route, *, forced_outcome=None, observe=False, policy=None, hop=None):
        components = self._components(client, tool)
        configuration_digest = route.get("configuration_digest")  # absent only for reconciliation

        def admission(request):
            allocation = client.allocation.model_copy(update={
                "principal_ref": "machine:" + client.client_id, "target_ref": self.configuration.gateway_arn,
                "account_ref": self.configuration.account_id, "lob_ref": client.spoke_ref})
            specs = tuple(GatewayReservationSpec(
                name=component.component_ref,
                estimate=CostEstimate(amount=component.maximum_amount, rate_card_version=component.price_version),
                allocation=allocation.model_copy(update={"contract_ref": component.component_ref}),
                policy=policy) for component in components)
            metadata = {
                "configuration_digest": configuration_digest, "client_id": client.client_id,
                "application_ref": client.application_ref, "environment": client.environment,
                "scope_ref": client.scope_ref, "agent_ref": client.agent_ref,
                "billing_class": client.billing_class, "evidence_class": "provider-live",
                "rpc_id_digest": route["rpc_id_digest"], "method": route["method"],
                "started_at": route["started_at"], "spoke_ref": client.spoke_ref,
                "components": [{"component_ref": c.component_ref,
                                "event_id": "usage:" + hashlib.sha256(
                                    (request.request_id + "\0" + c.component_ref).encode()).hexdigest(),
                                "kind": c.kind, "price_version": c.price_version,
                                "maximum_amount_usd": str(c.maximum_amount)}
                               for c in components]}
            if "client_rpc_ref" in route:
                metadata.update(client_rpc_ref=route["client_rpc_ref"],
                                request_body_digest=route["request_body_digest"])
            joins = _join_keys(hop or {})
            # The response-side join line (_log_response) reads the request's keys back from the correlation.
            metadata.update({key: value for key, value in joins.items() if value is not None})
            return GatewayAdmission(specs, metadata=metadata, session_id=joins["session.id"], trace_id=joins["trace_id"])

        def outcome(response):
            if forced_outcome is not None:
                return forced_outcome
            try:
                result = self._result(response, route)
                for component in components:
                    _amount(component, result, route)
                return GatewaySettlementOutcome.SUCCESS
            except Exception:
                # An unsuccessful or unprovable response does not prove paid
                # dispatch never happened. The SDK conservatively commits holds.
                return GatewaySettlementOutcome.UNKNOWN

        def usage(document, response, _usage, reservations):
            metadata = document["metadata"]
            if metadata["configuration_digest"] != configuration_digest \
                    or metadata["client_id"] != client.client_id \
                    or metadata["scope_ref"] != client.scope_ref:
                raise ValueError("Settlement authority does not match admitted application")
            result = self._result(response, route)
            by_component = {item["component_ref"]: item for item in metadata["components"]}
            configured = {item.component_ref: item for item in components}
            if set(by_component) != set(configured) or len(reservations) != len(configured):
                raise ValueError("Settlement component set differs from admission")
            stamp = self.routing.settlement_time(response.request_id, configuration_digest)
            events = []
            for reservation in reservations:
                component_ref = reservation.allocation.contract_ref
                component, descriptor = configured[component_ref], by_component[component_ref]
                if descriptor["reservation_id"] != reservation.reservation_id \
                        or descriptor["price_version"] != component.price_version:
                    raise ValueError("Reservation-to-usage association is invalid")
                events.append(UsageEvent(
                    event_id=descriptor["event_id"], occurred_at=stamp,
                    kind=component.kind, service=component.service, operation=component.operation,
                    resource_ref=self.configuration.gateway_arn, invocation_ref=response.request_id,
                    provider_request_ref=response.request_id, quantities={"invocations": 1},
                    estimate=CostEstimate(amount=_amount(component, result, route),
                                          rate_card_version=component.price_version),
                    allocation=reservation.allocation, outcome="success",
                    attributes={"component_ref": component_ref, "reservation_id": reservation.reservation_id,
                                "application_ref": client.application_ref, "environment": client.environment,
                                "scope_ref": client.scope_ref, "agent_ref": client.agent_ref,
                                "billing_class": client.billing_class, "evidence_class": "provider-live",
                                "provider_billing_final": False,
                                **({"usage_receipt": _metered(component, result, response.request_id)[1]}
                                   if is_http(route) and component.kind != "gateway" else {})}))
            return tuple(events)

        ledger = self.ledgers[self.key(client)]
        # SDK transaction owns both the monetary commit and immutable outbox.
        controller = FinOpsController(BudgetGuard(ledger, clock=self.now), InMemoryUsageSink())
        return GatewayFinOpsInterceptor(
            controller, BoundCorrelation(self.correlations[self.key(client)], observe=observe),
            admission_planner=admission, usage_planner=usage, outcome_classifier=outcome,
            correlation_ttl_seconds=self.configuration.correlation_ttl_seconds,
            settlement_lease_seconds=SETTLEMENT_LEASE_SECONDS,
            release_on_denial=True)  # the routing claim below makes each native request ID exclusive

    def _result(self, response, route):
        if response.status_code >= 400:
            raise ValueError("Gateway response cannot prove ordinary successful dispatch")
        if is_http(route):
            usage, source = provider_usage(response)  # the provider's response only, never the client's request
            return {"usage": usage, "usage_receipt": source}
        if route["method"] == "notifications/initialized" and response.body in (None, ""):
            return {}
        body = _json(response.body)
        if body.get("jsonrpc") != "2.0" or set(body) != {"jsonrpc", "id", "result"} \
                or _rpc_id(body["id"]) != route["rpc_id_digest"] or not isinstance(body["result"], dict):
            raise ValueError("Response must bind the exact admitted JSON-RPC request")
        result = body["result"]
        if route["method"] != "tools/call":
            return result
        if result.get("isError", False) is not False \
                or set(result) - {"content", "structuredContent", "isError"}:
            raise ValueError("Tool result cannot prove successful metered execution")
        structured, content = result.get("structuredContent"), result.get("content")
        textual = None
        if content is not None:
            if not isinstance(content, list) or len(content) != 1 or not isinstance(content[0], dict) \
                    or set(content[0]) != {"type", "text"} or content[0]["type"] != "text":
                raise ValueError("Tool result needs exactly one JSON text receipt")
            textual = _json(content[0]["text"])
        if structured is not None and not isinstance(structured, dict):
            raise ValueError("Structured tool receipt must be an object")
        if structured is not None and textual is not None and structured != textual:
            raise ValueError("Tool receipt representations conflict")
        result = structured if structured is not None else textual
        if not isinstance(result, dict):
            raise ValueError("Tool usage receipt is missing")
        return result

    def request(self, event, context=None):
        """Request interceptor: admit or refuse the call (every fault becomes a refusal)."""
        body, native_id = None, None
        protocol = "http" if isinstance(event, dict) and isinstance(event.get("http"), dict) else "mcp"
        request = event.get(protocol, {}).get("gatewayRequest") if isinstance(event, dict) else None
        traceparent = _traceparent(request.get("headers")) if isinstance(request, dict) else None
        native_context = context
        # A refusal before the body is parsed still answers the caller's JSON-RPC id: the Gateway refuses an
        # interceptor response whose id is null (HTTP 500 InterceptorException, live B1 2026-11-11).
        addressed = {"id": _native_rpc_id(event)}
        with contextlib.suppress(ValueError):  # _request refuses a missing native id itself
            native_id = _native_request_id(context)
        try:
            native_id, client, tool, route, canonical, context, _session, hop = self._request(event, context)
            http = is_http(route)
            native = canonical[protocol]["gatewayRequest"]
            body = _json(native["body"], encoded=True) if http else native["body"]
            control, route["configuration_digest"] = self._admit(client, tool)
            policy = self._budget_policy(client, tool, control)

            def guarded(value):  # the model input ApplyGuardrail reads: MCP tool arguments or the HTTP body
                return json.dumps(value if http else value["params"]["arguments"], sort_keys=True)

            if tool is not None:  # first step on a model route, before any claim or hold
                self._model_limits(tool, control, body, http)
                self._guard(client, tool, "INPUT", guarded(body), control)

            def revalidate(candidate):  # I1: a transformed body passes the full admission checks again
                again = copy.deepcopy(event)
                again[protocol]["gatewayRequest"]["body"] = _encode(candidate) if http else candidate
                _, same, _, checked, revalidated, _, _, _ = self._request(again, native_context)
                if (same.scope_ref, *(checked[key] for key in ("method", "tool_name", "rpc_id_digest"))) != (
                        client.scope_ref, *(route[key] for key in ("method", "tool_name", "rpc_id_digest"))):
                    raise ValueError("A transform cannot change the client, operation, tool or RPC id")
                again_body = revalidated[protocol]["gatewayRequest"]["body"]
                return _json(again_body, encoded=True) if http else again_body

            chained = self._custom_chain("request", client, route, native_id, body, native_context, control, revalidate)
            transformed = chained != body
            if transformed:  # the holds and the RPC alias bind to the final body
                body = chained
                native["body"] = _encode(body) if http else body
                if "request_body_digest" in route:
                    route["request_body_digest"] = content_digest(body)
                if tool is not None:
                    self._model_limits(tool, control, body, http)
                    self._guard(client, tool, "INPUT", guarded(body), control)
            if "client_rpc_ref" in route:
                cached = self._client_retry(client, native_id, route)
                if cached is not None:
                    return cached
            if not self.routing.claim(native_id, route, self.configuration.correlation_ttl_seconds):
                raise Refusal(RefusalCode.REQUEST_REPLAY, "native_request_replay", 409)
            if "client_rpc_ref" in route:
                alias = self.rpc_aliases.get(self.key(client))
                if alias is None or alias.claim(
                        native_id, route, self.configuration.correlation_ttl_seconds) != route["client_rpc_ref"]:
                    raise ValueError("A new request requires its immutable exact client RPC correlation")
            result = self._interceptor(client, tool, route, policy=policy, hop=hop).request(
                canonical, context)
            if "transformedGatewayResponse" not in result[protocol]:
                try:
                    self.routing.admitted(native_id, route["configuration_digest"])
                except Exception:
                    self._release_before_dispatch(client, tool, route, context, protocol)
                    raise
                forwarded = self._forwarded(tool, route, hop, body, native["body"], transformed)
                if forwarded:
                    result[protocol]["transformedGatewayRequest"] = forwarded
                self._log_call(client, native_id, hop)
            return annotate_refusal(result, request_id=native_id, traceparent=traceparent)
        except Refusal as refusal:
            return refuse(refusal.code, body=body or addressed, request_id=native_id, traceparent=traceparent,
                          reason=refusal.reason, status_code=refusal.status_code, protocol=protocol)
        except BudgetContention:
            # Bounded hold retries ran out on write conflicts: retryable, never a budget or admission denial.
            return refuse(RefusalCode.SETTLEMENT_UNAVAILABLE, body=body or addressed, request_id=native_id,
                          traceparent=traceparent, reason="budget_hold_contention", status_code=503,
                          protocol=protocol)
        except Exception:
            # Uncertain reserve/journal writes are retained for SDK reconciliation.
            LOGGER.warning("Gateway admission failed", extra={"request_id": native_id}, exc_info=True)
            return refuse(RefusalCode.ADMISSION_DENIED, body=body or addressed, request_id=native_id, traceparent=traceparent,
                          reason="admission_unavailable", status_code=403, protocol=protocol)

    def _forwarded(self, tool, route, hop, body, native_body, transformed):
        """What the Gateway forwards in place of the caller's request, or None for the request as sent.

        A Runtime target gets the verified user and client headers (DR18), over any value the caller sent: the
        interceptor's headers win (gateway-headers.html). A Lambda tool gets ``_aigp`` in its arguments, the one
        channel a Lambda target receives (it gets no headers); the holds and the RPC alias stay on the caller's body.
        """
        if is_http(route):
            if tool.route_kind != "a2a":
                return {"body": native_body} if transformed else None
            return {"headers": {RUNTIME_USER_ID_HEADER: hop["user"], RUNTIME_CLIENT_ID_HEADER: hop["client"]},
                    "body": native_body}
        lambda_tool = tool is not None and route["method"] == "tools/call" and tool.target_type == "lambda"
        if not (transformed or lambda_tool or (tool is not None and tool.metadata_schema_by_argument)):
            return None
        if lambda_tool:
            body = copy.deepcopy(body)
            body["params"]["arguments"][AIGP_ARGUMENT] = hop
        return {"body": body}

    def _log_call(self, client, native_id, hop):
        """One join line per admitted request (DR18): the conversation, user, client, trace and the holds. Allowlisted
        fields only: identifiers and amounts, never a token, argument or answer."""
        record = self.correlations[self.key(client)].get(native_id)
        components = record.document["metadata"]["components"] if record is not None else ()
        LOGGER.info("aigp.call", extra={
            "event": "aigp.call", **{key: value for key, value in _join_keys(hop).items() if value is not None},
            "enduser.id": hop.get("user"), "aigp.client.id": hop.get("client"), "request_id": native_id,
            "reservations": [{"id": item.get("reservation_id"), "amount": item.get("maximum_amount_usd")}
                             for item in components]})

    def _log_response(self, client, native_id, response, amount):
        """The response-side join line (e2e observability mandate): the settled outcome, status, size and amount on the
        request's keys. Identifiers and sizes only; the body stays in the Gateway's masked vended logs."""
        record = self.correlations[self.key(client)].get(native_id)
        joins = record.document["metadata"] if record is not None else {}
        body = response.body
        if not isinstance(body, bytes | str):
            body = json.dumps(body, separators=(",", ":"), default=str)
        size = len(body.encode() if isinstance(body, str) else body)
        LOGGER.info("aigp.call.response", extra={
            "event": "aigp.call.response", "session.id": joins.get("session.id"),
            "trace_id": joins.get("trace_id"), "request_id": native_id,
            "outcome": getattr(record, "outcome", None), "status": response.status_code,
            "response_bytes": size, "settled_amount": str(amount)})

    def response(self, event, context=None):
        """Response interceptor: settle the admitted request; a settlement fault withholds the answer."""
        protocol = "http" if isinstance(event, dict) and isinstance(event.get("http"), dict) else "mcp"
        try:
            native_id = _native_request_id(context)
        except ValueError:
            # Without a native request ID AIGP admitted nothing: the response is AWS's own.
            return _passthrough_native(event)
        if native_error(event):
            self._settle_native_error(native_id, event, context)
            return _passthrough_native(event)
        route = None
        try:
            route = self.routing.get(native_id)
            output = self._settle(native_id, route, event, context)
            self._cache_result(native_id, route, output)
            return output
        except Refusal as refusal:
            return refuse(refusal.code, body=None, request_id=native_id,
                          traceparent=(route or {}).get("traceparent"),
                          reason=refusal.reason, status_code=refusal.status_code, protocol=protocol)
        except Exception:
            # G-8: the call ran but AIGP could not prove its settlement, so the answer is withheld.
            # Not retryable (403): a retry would pay again; SETTLEMENT_UNAVAILABLE 503 is request-side only.
            LOGGER.warning("Gateway settlement failed", extra={"request_id": native_id}, exc_info=True)
            return refuse(RefusalCode.RESPONSE_WITHHELD, body=None, request_id=native_id,
                          traceparent=(route or {}).get("traceparent"),
                          reason="settlement_unproven", status_code=403, protocol=protocol)

    def _client_retry(self, client, native_id, route):
        """T2 client retry: the same RPC id under a new Gateway request ID; ``None`` for a new request."""
        alias = self.rpc_aliases.get(self.key(client))
        existing = None if alias is None else alias.get(route["rpc_id_digest"])
        if existing is None or existing["native_request_id"] == native_id:
            return None  # a new RPC id, or a Gateway retry of the same request (G-1)
        if existing["request_body_digest"] != route["request_body_digest"]:
            raise Refusal(RefusalCode.REQUEST_REPLAY, "rpc_id_reused_with_different_body", 409)
        cached = alias.cached_result(existing)
        if cached is None:
            raise Refusal(RefusalCode.RESPONSE_WITHHELD, "retry_result_unavailable", 403)
        return {"interceptorOutputVersion": "1.0",
                "mcp": {"transformedGatewayResponse": {"statusCode": 200, "body": cached}}}

    def _release_before_dispatch(self, client, tool, route, context, protocol="mcp"):
        """G-3 interim: the holds are released when ``admitted`` fails, since the call is refused."""
        native = {protocol: {"gatewayResponse": {"statusCode": 503, "body": {}}}}
        try:
            self._interceptor(client, tool, route, forced_outcome=GatewaySettlementOutcome.PRE_DISPATCH).response(
                native, context)
        except Exception:
            # Holds stay reserved; reconciliation settles them conservatively.
            LOGGER.warning("Pre-dispatch release deferred", exc_info=True)

    def _cache_result(self, native_id, route, output):
        """G-2: keep the settled answer on the RPC alias; a failure only means a retry is withheld."""
        answer = output.get("mcp", {}).get("transformedGatewayResponse", {})
        if "client_rpc_ref" not in route or answer.get("statusCode", 200) != 200 \
                or not isinstance(answer.get("body"), dict):
            return
        alias = self.rpc_aliases.get(self.key(self._bound(route)))
        try:
            if alias is not None:
                alias.store_result(native_id, route, answer["body"], self.configuration.correlation_ttl_seconds)
        except Exception:
            LOGGER.warning("Result cache write failed", extra={"request_id": native_id}, exc_info=True)

    def _settle_native_error(self, native_id, event, context):
        """Release before dispatch, conservative full hold after it; the error itself is untouched."""
        try:
            route = self.routing.get(native_id)
            if route is None:
                return  # AIGP never claimed it, so it holds nothing
            client = self._bound(route)
            if self.correlations[self.key(client)].get(native_id) is None:
                return  # orphan holds are settled conservatively by reconciliation
            tool = next((item for item in client.tools if item.name == route["tool_name"]), None)
            dispatched = route["status"] == "admitted"
            outcome = GatewaySettlementOutcome.UNKNOWN if dispatched else GatewaySettlementOutcome.PRE_DISPATCH
            native = (event.get("mcp") or {}).get("gatewayResponse")
            if native is not None and not isinstance(native.get("body"), dict):  # outcome is forced
                event = {**event, "mcp": {**event["mcp"], "gatewayResponse": {**native, "body": {}}}}
            self._interceptor(client, tool, route, forced_outcome=outcome).response(event, context)
            if dispatched:
                self.routing.mark_outcome_unknown(native_id, route["configuration_digest"])
        except Exception:
            # Holds stay reserved; reconciliation settles them conservatively.
            LOGGER.warning("Native error settlement deferred", extra={"request_id": native_id}, exc_info=True)

    def _settle(self, native_id, route, event, context):
        if route is None or route["status"] != "admitted":
            raise ValueError("A successful response requires its admitted native route")
        client = self._bound(route)
        tool = next((item for item in client.tools if item.name == route["tool_name"]), None)
        version = route["configuration_digest"]
        try:
            head = self.head.current()
        except OverridesStale:
            # The call already ran: withheld, not retryable (G-8); the holds stay for reconciliation.
            raise Refusal(RefusalCode.RESPONSE_WITHHELD, "control_state_stale", 403) from None
        if version != self._current_versions(head)[self.key(client)]:
            control = self._control(head, client)
            if control is None or version not in control.versions:
                raise Refusal(RefusalCode.CONTROL_BUNDLE_INVALID, "client_version_retired", 409)
            # N-1 (an older configuration or bundle): it keeps the full hold.
            # shortcut: a bundle-only change also takes this path, so in-flight calls over-hold; price
            # N-1 exactly if bundles change often.
            self._interceptor(client, tool, route, forced_outcome=GatewaySettlementOutcome.UNKNOWN).response(
                event, context)
            if self.correlations[self.key(client)].get(native_id).status != "settled":
                raise ValueError("Settlement cannot yet be proven complete")
            response = parse_response(event, context)
            self._guard_output(client, tool, response, route)
            self._custom_chain("response", client, route, native_id, lambda: _response_json(response, route), context)
            self._log_response(client, native_id, response, sum(
                component.maximum_amount for component in self._components(client, tool)))  # the full hold
            return self._filtered(client, route, response, _passthrough_native(event))
        if (route["method"] == "tools/call" or is_http(route)) and tool is None:
            raise ValueError("Response tool authority is unavailable")
        record = self.correlations[self.key(client)].get(native_id)
        if record is None or record.document["metadata"]["configuration_digest"] != version:
            raise ValueError("Response requires its original approved correlation")
        response = parse_response(event, context)
        # Settlement always runs before optional output filtering/projections.
        result = self._interceptor(client, tool, route, observe=self.key(client) in self.projections).response(
            event, context)
        settled = self.correlations[self.key(client)].get(native_id)
        if settled.status != "settled":
            raise ValueError("Settlement cannot yet be proven complete")
        proved_result = self._result(response, route)
        amount = sum(_amount(component, proved_result, route) for component in self._components(client, tool))
        self._guard_output(client, tool, response, route)
        self._custom_chain("response", client, route, native_id, lambda: _response_json(response, route), context)
        self._enqueue_observation(client, native_id)
        self._log_response(client, native_id, response, amount)
        return self._filtered(client, route, response, result)

    def _guard_output(self, client, tool, response, route):
        if tool is not None and tool.route_kind == "model":
            body = (lambda: _response_json(response, route)) if is_http(route) else _json(response.body).get("result")
            self._guard(client, tool, "OUTPUT", (lambda: json.dumps(body(), sort_keys=True)) if callable(body)
                        else json.dumps(body, sort_keys=True))

    def _enqueue_observation(self, client, native_id):
        """Fast path after the answer; the outbox row from settlement covers a failed send."""
        if client.client_id not in self.projections:
            return
        try:
            self.observations({"binding": self.key(client), "request_id": native_id})
        except Exception:
            LOGGER.error("Observation enqueue failed", extra={"request_id": native_id}, exc_info=True)

    def observe(self, message):
        """Sweeper step: project one settled request from durable state; idempotent."""
        # A message queued before T8.3 names its binding by client ID.
        if not isinstance(message, dict) or set(message) not in ({"binding", "request_id"}, {"client_id", "request_id"}):
            raise ValueError("Observation message is not the closed contract")
        client = self._bound(message)
        route = self.routing.get(message["request_id"])
        record = self.correlations[self.key(client)].get(message["request_id"])
        if route is None or self._bound(route) is not client or record is None or record.status != "settled":
            raise ValueError("Observation requires a settled request of the same client")
        self._project(client, route, record.document, message["request_id"])
        if self.key(client) in self.projections:
            self.correlations[self.key(client)].observed(message["request_id"])

    def sweep_observations(self, *, limit=100):
        """Scheduled sweeper step: project every outbox row the after-answer queue missed."""
        if type(limit) is not int or not 1 <= limit <= 100:
            raise ValueError("The observation sweep must be bounded")
        swept = failed = 0
        for binding in self.projections:
            for request_id in self.correlations[binding].pending_observations(limit=limit):
                swept += 1
                try:
                    self.observe({"binding": binding, "request_id": request_id})
                except Exception:
                    failed += 1  # the row stays pending; the next run retries it
                    LOGGER.warning("Observation outbox row not yet projected",
                                   extra={"request_id": request_id}, exc_info=True)
        return {"swept": swept, "failed": failed}

    def _filtered(self, client, route, response, result):
        if route["method"] == "tools/list":
            body = _json(response.body)
            tools = body.get("result", {}).get("tools") if isinstance(body.get("result"), dict) else None
            if not isinstance(tools, list) or len(tools) > 256 \
                    or any(not isinstance(item, dict) or not isinstance(item.get("name"), str) for item in tools):
                raise ValueError("Gateway tool catalogue is invalid")
            allowed = {item.name for item in client.tools}
            body["result"] = {"tools": [item for item in tools if item["name"] in allowed]}
            result["mcp"]["transformedGatewayResponse"] = {
                "statusCode": response.status_code, "body": body}
        return result

    def _project(self, client, route, document, request_id):
        writer = self.projections.get(self.key(client))
        if writer is None:
            return
        # Only owner-committed immutable outbox facts can become cost observations.
        event_reader = self.usage_readers.get(self.key(client))
        if not callable(event_reader):
            raise ValueError("Authoritative SDK usage outbox read-back is required")
        for descriptor in document["metadata"]["components"]:
            event = event_reader(descriptor["event_id"])
            if event is None:
                # Conservative error settlement has no ordinary metered usage proof.
                continue
            event = UsageEvent.model_validate(event)
            if event.provider_request_ref != request_id \
                    or event.attributes.get("reservation_id") != descriptor["reservation_id"]:
                raise ValueError("Outbox projection differs from its exact SDK reservation")
            stamp = event.occurred_at
            started = datetime.fromisoformat(route["started_at"])
            window_start = min(started, stamp - timedelta(microseconds=1))
            common = dict(application_ref=client.application_ref, environment=client.environment,
                          scope_ref=client.scope_ref, resource_ref=client.resource_ref, owner_ref=client.owner_ref,
                          source="aws:shared-gateway", evidence_class="provider-live",
                          billing_class=client.billing_class, observed_at=stamp,
                          expires_at=stamp + timedelta(seconds=client.projection.freshness_seconds),
                          release_ref=client.release_ref)
            writer.put(ConsumerObservation(
                event_ref=event.event_id, event_type="cost", **common,
                payload=CostPayload(kind="priced-usage", amount=event.estimate.amount, currency="USD",
                                    window_start=window_start, window_end=stamp,
                                    ledger_ref=client.ledger_table_arn, ledger_event_ref=event.event_id,
                                    price_version=event.estimate.rate_card_version)))
        # Request measurements require proved successful native settlement.
        stamp = self.routing.settlement_time(request_id, route["configuration_digest"])
        started = datetime.fromisoformat(route["started_at"])
        common = dict(application_ref=client.application_ref, environment=client.environment,
                      scope_ref=client.scope_ref, resource_ref=client.resource_ref, owner_ref=client.owner_ref,
                      source="aws:shared-gateway", evidence_class="provider-live", billing_class=client.billing_class,
                      observed_at=stamp, expires_at=stamp + timedelta(seconds=client.projection.freshness_seconds),
                      release_ref=client.release_ref)
        ref = hashlib.sha256(request_id.encode()).hexdigest()
        proved_success = all(
            event_reader(descriptor["event_id"]) is not None for descriptor in document["metadata"]["components"])
        writer.put(ConsumerObservation(
            event_ref="metric:" + ref, event_type="metric", **common,
            payload=MetricPayload(metric="requests", value=1, unit="Count", statistic="Sum",
                                  window_start=min(started, stamp - timedelta(microseconds=1)), window_end=stamp)))
        writer.put(ConsumerObservation(
            event_ref="trace:" + ref, event_type="trace", **common,
            payload=TracePayload(trace_ref="trace:" + ref, span_ref="span:" + ref,
                                 operation=route["method"].replace("/", "."),
                                 started_at=min(started, stamp), ended_at=stamp,
                                 status="ok" if proved_success else "error")))
        if not proved_success:
            writer.put(ConsumerObservation(
                event_ref="error:" + ref, event_type="metric", **common,
                payload=MetricPayload(metric="errors", value=1, unit="Count", statistic="Sum",
                                      window_start=min(started, stamp - timedelta(microseconds=1)), window_end=stamp)))

    def reconcile(self, *, limit=100):
        """Reconcile expired admissions for every client, at most limit each."""
        if type(limit) is not int or not 1 <= limit <= 100:
            raise ValueError("Reconciliation must be bounded")
        # Every client owns an isolated ledger; reconciliation preserves missing
        # response holds using the same SDK orphan/recovery implementation.
        return {self.key(client): self._interceptor(
            client, None, {"rpc_id_digest": "", "method": "ping", "started_at": self.now().isoformat()}
        ).reconcile_expired(limit=limit) for client in self.configuration.clients}


def _join_keys(hop):
    """The ledger and log join keys of one hop: the conversation and the W3C trace ID (traceparent's second field)."""
    trace = hop.get("trace")
    return {"session.id": hop.get("session"), "trace_id": trace.split("-")[1] if trace else None}


def _amount(component, result, route):
    """The settled amount: the receipt's exact amount on MCP; the provider's token usage at the approved price on an
    HTTP model route (_metered); the approved maximum on an MCP tool result that carries no receipt at all (a plain
    Lambda target such as the kit's search_docs). A receipt that is present is always checked exactly."""
    if component.kind != "gateway" and is_http(route):
        return _metered(component, result)[0]
    if component.kind != "gateway" and _receipt_absent(component, result):
        return component.maximum_amount
    return actual_amount(component, result)


# An approved model component counts one token kind (host.py approved_model_routes: /usage/<counts>).
TOKEN_FACTORS = ("/usage/input_tokens", "/usage/output_tokens")


def _metered(component, result, request_id=None):
    """(settled amount, usage_receipt) of an HTTP route component. The provider's token count times the approved
    per-token price (the catalog's unit_price_usd, the single owner), never above the hold. The approved maximum
    when there is no usage to price: ``missing`` (no provider receipt), ``unpriced`` (no token factor, or cache
    writes this component cannot price) and ``exceeds-hold`` (more tokens than admitted, logged as a finding)."""
    usage = result.get("usage")
    factor = component.factors[0] if len(component.factors) == 1 else None
    if usage is None:
        return component.maximum_amount, "missing"
    if factor is None or factor.pointer not in TOKEN_FACTORS \
            or usage.cache_write_5m_input_tokens or usage.cache_write_1h_input_tokens:
        return component.maximum_amount, "unpriced"
    # Cache reads are charged as full input tokens: over, never under.
    quantity = usage.input_tokens + usage.cache_read_input_tokens if factor.pointer == TOKEN_FACTORS[0] \
        else usage.output_tokens
    if quantity > factor.maximum:
        if request_id is not None:
            LOGGER.warning("Provider usage exceeds the approved hold; settled at the hold", extra={
                "request_id": request_id, "component_ref": component.component_ref,
                "quantity": quantity, "maximum": factor.maximum})
        return component.maximum_amount, "exceeds-hold"
    return component.unit_price_usd * quantity, result["usage_receipt"]


def _receipt_absent(component, result):
    """True only when the successful tool result holds nothing at the receipt's top-level key."""
    root = component.receipt_pointer.split("/")[1].replace("~1", "/").replace("~0", "~")
    return isinstance(result, dict) and root not in result


def _response_json(response, route):
    return _json(response.body, encoded=True) if is_http(route) else _json(response.body)


def _passthrough_native(event):
    """Return the native response byte for byte: no AIGP rewrite of AWS errors (G17)."""
    if isinstance(event.get("http"), dict):
        return {"interceptorOutputVersion": "1.0", "http": {}}  # an empty http object passes it through unchanged
    response = event["mcp"]["gatewayResponse"]
    transformed = {"body": copy.deepcopy(response.get("body"))}
    if "statusCode" in response:
        transformed["statusCode"] = response["statusCode"]
    return {"interceptorOutputVersion": "1.0", "mcp": {"transformedGatewayResponse": transformed}}


@lru_cache(maxsize=1)
def _readers():
    """The head and overrides readers, one per process: a new pin rebuilds the host, not the AppConfig sessions."""
    import boto3

    from aigp_console_api.providers.aws.override_reader import configured_readers
    return configured_readers(boto3.client("appconfigdata", region_name=os.environ.get("AWS_REGION")))


def head_pinned_reference(head_reader):
    """DR24 A5: the pin the served Gateway head carries, so its versions and the configuration they were computed
    from arrive in one document. A v1 head (no pin) or a stale head falls back to the pin profile (A1) for one roll;
    a stale head is then refused in ``_admit``. shortcut: drop the fallback after the roll (runbook
    np-live-batch-1.md, "Approved configuration pin in the Gateway head")."""
    from aigp_console_api.providers.aws import platform_onboarding
    from aigp_console_api.providers.aws.override_reader import OverridesStale

    try:
        pin = head_reader.current().approved_configuration
    except OverridesStale:
        pin = None
    return platform_onboarding.configured_reference() if pin is None else platform_onboarding.head_reference(pin)


def configured_host():
    # DR24 A1/A5: the pin is read at run time from the Gateway head, so a new pin builds the host once more.
    """Build the host from the pinned head and overrides."""
    head, overrides = _readers()
    return _host(head_pinned_reference(head), head, overrides)


@lru_cache(maxsize=1)
def _host(reference, head, overrides):
    import boto3

    from agentic_harness.shared.aws import sdk_config
    from aigp_console_api.providers.aws.platform_onboarding import load_configuration
    platform_configuration = load_configuration(reference=reference)
    configuration = platform_configuration.shared_gateway
    if configuration is None:
        raise ValueError("Approved shared Gateway composition is missing")
    if os.environ.get("AWS_REGION") != configuration.region \
            or boto3.client("sts", region_name=configuration.region).get_caller_identity().get("Account") != configuration.account_id:
        raise ValueError("Shared Gateway host account and Region do not match the approved target")
    resource = boto3.resource("dynamodb", region_name=configuration.region)
    transaction_client = boto3.client("dynamodb", region_name=configuration.region)
    routing = DynamoDBGatewayRouting(resource.Table(configuration.routing_table_arn.rsplit("/", 1)[1]))
    ledgers, correlations, projections, usage_readers, rpc_aliases = {}, {}, {}, {}, {}
    for client in configuration.clients:
        ledgers[configuration.binding_key(client)] = DynamoDBBudgetLedger(
            client.ledger_table_arn.rsplit("/", 1)[1], region_name=configuration.region,
            resource=resource, transaction_client=transaction_client,
            shared_table_name=configuration.shared_ledger_table_arn
            and configuration.shared_ledger_table_arn.rsplit("/", 1)[1])
        correlations[configuration.binding_key(client)] = DynamoDBObservationOutboxCorrelation(
            client.correlation_table_arn.rsplit("/", 1)[1], client.client_id, region_name=configuration.region,
            resource=resource)
        rpc_aliases[configuration.binding_key(client)] = DynamoDBClientRpcCorrelation(
            resource.Table(client.correlation_table_arn.rsplit("/", 1)[1]), client,
            client_configuration_digest(configuration, client))
        projections[configuration.binding_key(client)] = DynamoDBObservationWriter(
            resource.Table(client.projection.table_arn.rsplit("/", 1)[1]), client.projection,
            retention_seconds=platform_configuration.consumer_observation_retention_seconds,
        )
        usage_readers[configuration.binding_key(client)] = DynamoDBUsageReader(
            resource.Table(client.ledger_table_arn.rsplit("/", 1)[1])).get
    queue_url = os.environ.get("AIGP_GATEWAY_OBSERVATION_QUEUE_URL")
    sqs = boto3.client("sqs", region_name=configuration.region)

    def observations(message):
        if not queue_url:
            raise ValueError("The after-answer observation queue is not configured for this function")
        sqs.send_message(QueueUrl=queue_url, MessageBody=json.dumps(message, sort_keys=True))

    return SharedGatewayHost(
        configuration, verifier=CognitoMachineVerifier(
            configuration.issuer, allowed_clients=[client_id for client in configuration.clients for client_id in
                                                (client.client_id, client.agent_client and client.agent_client.client_id) if client_id]),  # the agent's own client too (R7)
        routing=routing,
        ledgers=ledgers, correlations=correlations, head=head, overrides=overrides,
        pin=(reference.key, reference.version, reference.digest), projections=projections, usage_readers=usage_readers, rpc_aliases=rpc_aliases,
        observations=observations, guardrail_client=boto3.client("bedrock-runtime", region_name=configuration.region),
        chain=CustomInterceptorChain(AwsLambdaInvoker(boto3.client(
            "lambda", region_name=configuration.region,
            # The chain enforces each entry's deadline; one attempt, because the Gateway itself retries.
            config=sdk_config(connect_timeout=2, read_timeout=10, total_max_attempts=1)))))


def request_handler(event, context):
    """Lambda entry point for the request interceptor."""
    return configured_host().request(event, context)


def response_handler(event, context):
    """Lambda entry point for the response interceptor."""
    return configured_host().response(event, context)


def observation_handler(event, _context):
    """Observation sweeper: SQS records after the answer, or the scheduled sweep of the outbox rows.

    Failed SQS records retry, then go to the DLQ; a failed outbox row stays pending for the next sweep.
    """
    if isinstance(event, dict) and event.get("operation") is not None:
        if event != {"operation": "sweep-observation-outbox", "limit": 100}:
            raise ValueError("Only the approved bounded observation sweep is accepted")
        result = configured_host().sweep_observations(limit=100)
        if result["failed"]:
            raise RuntimeError("Observation outbox rows are still pending")
        return result
    records = event.get("Records") if isinstance(event, dict) else None
    if not isinstance(records, list) or not 1 <= len(records) <= 10:
        raise ValueError("Only the approved bounded SQS batch is accepted")
    host, failures = configured_host(), []
    for record in records:
        try:
            host.observe(json.loads(record["body"]))
        except Exception:
            LOGGER.warning("Observation write failed", extra={"message_id": record.get("messageId")}, exc_info=True)
            failures.append({"itemIdentifier": record.get("messageId")})
    return {"batchItemFailures": failures}


def reconciliation_handler(event, _context):
    """Lambda entry point for expiry reconciliation; only the fixed reconcile event is accepted."""
    if event != {"operation": "reconcile-expired", "limit": 100}:
        raise ValueError("Only the approved bounded reconciliation schedule is accepted")
    results = configured_host().reconcile(limit=100)
    failed = sum(result.failed for result in results.values())
    if failed:
        raise RuntimeError("Shared Gateway reconciliation has incomplete native settlements")
    return {"clients": len(results), "failed": 0}
