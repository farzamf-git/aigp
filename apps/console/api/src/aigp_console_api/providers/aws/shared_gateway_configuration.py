"""Closed deployment authority for an application-neutral shared MCP Gateway."""

from __future__ import annotations

import copy
import re
from decimal import Decimal
from typing import Annotated, Literal

from pydantic import Field, model_serializer, model_validator

from agentic_harness.governance.finops import AllocationContext
from agentic_harness.shared.contracts import ImmutableSchema
from agentic_harness.shared.identity.authentication.cognito import cognito_pool
from aigp_console_api.onboarding.canonical import content_digest
from aigp_console_api.providers.aws.consumer_projection import ConsumerProjectionBinding

Ref = Annotated[str, Field(min_length=1, max_length=128, pattern=r"^[A-Za-z0-9][A-Za-z0-9_.:/@-]*$")]
Pointer = Annotated[str, Field(pattern=r"^(?:/[A-Za-z0-9_.~-]+)+$", max_length=256)]
Money = Annotated[Decimal, Field(gt=0, allow_inf_nan=False)]
# T7: the interceptor Lambda timeouts in shared-interceptors.yaml (a template test pins them).
REQUEST_FUNCTION_TIMEOUT_SECONDS, RESPONSE_FUNCTION_TIMEOUT_SECONDS, SETTLEMENT_MARGIN_SECONDS = 30, 60, 30
# The settlement lease outlives one ResponseFunction run plus margin (G-7).
SETTLEMENT_LEASE_SECONDS = RESPONSE_FUNCTION_TIMEOUT_SECONDS + SETTLEMENT_MARGIN_SECONDS
# The correlation outlives both interceptors plus margin; the rest of the TTL is the target's own time.
MIN_CORRELATION_TTL_SECONDS = (
    REQUEST_FUNCTION_TIMEOUT_SECONDS + RESPONSE_FUNCTION_TIMEOUT_SECONDS + SETTLEMENT_MARGIN_SECONDS)
TableArn = Annotated[str, Field(
    pattern=r"^arn:aws:dynamodb:[a-z0-9-]+:[0-9]{12}:table/[A-Za-z0-9_.-]{3,255}$")]


# One bounded quantity read from a receipt at a JSON pointer.
class ReceiptFactor(ImmutableSchema):
    pointer: Pointer
    minimum: int = Field(default=1, ge=0, le=1000000, strict=True)
    maximum: int = Field(ge=1, le=1000000, strict=True)  # the receipt dialect's integer bound

    @model_validator(mode="after")
    def finite_range(self):
        """Refuse inverted bounds."""
        if self.maximum < self.minimum:
            raise ValueError("Receipt factor bounds are inverted")
        return self


# One priced component of a tool call: unit price and its receipt factors.
class MonetaryComponent(ImmutableSchema):
    component_ref: Ref
    kind: Literal["gateway", "tool"]
    service: Ref
    operation: Ref
    price_version: Ref
    price_source_ref: str = Field(min_length=1, max_length=512)
    unit_price_usd: Money
    receipt_pointer: Pointer | None = None
    receipt_schema: dict | None = None
    amount_pointer: Pointer | None = None
    factors: tuple[ReceiptFactor, ...] = Field(default=(), max_length=4)

    @property
    def maximum_amount(self):
        """Return the component's maximum cost: unit price times every factor's maximum."""
        quantity = 1
        for factor in self.factors:
            quantity *= factor.maximum
        return self.unit_price_usd * quantity

    @model_validator(mode="after")
    def exact_receipt(self):
        """Check the receipt pointer and schema match the component kind."""
        from aigp_console_api.providers.aws.shared_gateway_receipts import validate_schema
        if self.kind == "gateway":
            if self.receipt_pointer is not None or self.receipt_schema is not None \
                    or self.amount_pointer is not None or self.factors:
                raise ValueError("Gateway invocation usage is one fixed priced unit")
        elif not self.receipt_pointer or not self.receipt_schema or not self.amount_pointer or not self.factors:
            raise ValueError("Tool components require a closed approved usage receipt")
        if self.receipt_schema is not None:
            validate_schema(self.receipt_schema)
        if len({factor.pointer for factor in self.factors}) != len(self.factors):
            raise ValueError("Usage quantity pointers must be unique")
        return self


# A tool the shared Gateway admits, with its schemas and priced components.
class ApprovedGatewayTool(ImmutableSchema):
    name: str = Field(min_length=1, max_length=256, pattern=r"^[A-Za-z0-9_][A-Za-z0-9_.:-]*$")
    target_id: str = Field(min_length=1, max_length=128)
    # A model route is a Gateway inference target; Guardrails apply only there.
    route_kind: Literal["tool", "model", "a2a"] = "tool"
    # A tool route's Gateway target type: only a Lambda target gets the ``_aigp`` identity argument (DR18). The
    # default is left out of the dump, so every approved configuration and client version before DR18 keeps its digest.
    target_type: Literal["lambda", "mcp-server", "openapi", "smithy", "api-gateway"] = "lambda"
    argument_schema: dict
    metadata_schema_by_argument: dict[str, dict] = Field(default_factory=dict, max_length=4)
    components: tuple[MonetaryComponent, ...] = Field(min_length=1, max_length=8)

    @model_serializer(mode="wrap")
    def _default_target_type_left_out(self, handler):
        dumped = handler(self)
        if dumped.get("target_type") == "lambda":
            del dumped["target_type"]
        return dumped

    @model_validator(mode="after")
    def closed_tool(self):
        """Check the tool's argument and metadata schemas are closed."""
        from aigp_console_api.providers.aws.shared_gateway_receipts import validate_schema
        validate_schema(self.argument_schema)
        for key, schema in self.metadata_schema_by_argument.items():
            if re.fullmatch(r"[A-Za-z_][A-Za-z0-9_]{0,63}", key) is None \
                    or key in self.argument_schema["properties"]:
                raise ValueError("Excluded metadata arguments must be exact and disjoint from tool inputs")
            validate_schema(schema)
        if any(c.kind != "tool" for c in self.components):
            raise ValueError("Tool components must describe tool-owned usage")
        if len({c.component_ref for c in self.components}) != len(self.components):
            raise ValueError("Tool component identities must be unique")
        return self


ClientId = Annotated[str, Field(pattern=r"^[a-zA-Z0-9]{1,128}$")]
Scopes = Annotated[tuple[str, ...], Field(min_length=1, max_length=16)]


def _exact_scopes(scopes):
    return len(set(scopes)) == len(scopes) and all(
        re.fullmatch(r"[A-Za-z0-9_.:/-]{1,256}", scope) is not None for scope in scopes)


class AgentClient(ImmutableSchema):
    """The Runtime agent's own machine client acting inside its binding (Token Vault M2M token on the
    Runtime -> Gateway hop): its exact scopes and the binding routes only it may call."""

    client_id: ClientId
    required_scopes: Scopes
    tools: tuple[str, ...] = Field(min_length=1, max_length=32)


# One client binding on the shared Gateway: scopes, application, environment and tools.
class SharedGatewayClient(ImmutableSchema):
    client_id: ClientId
    required_scopes: Scopes
    application_ref: Ref
    environment: Ref
    scope_ref: Ref
    spoke_ref: Ref  # the spoke the client was hooked up under (gap 40)
    agent_ref: Ref
    owner_ref: Ref
    resource_ref: str = Field(min_length=1, max_length=512)
    release_ref: Ref
    allocation: AllocationContext  # policy_ref names the budget; its caps come only from the Control head
    ledger_table_arn: TableArn
    correlation_table_arn: TableArn
    projection: ConsumerProjectionBinding
    billing_class: Literal["application-usage", "validation-canary"]
    gateway_component: MonetaryComponent
    tools: tuple[ApprovedGatewayTool, ...] = Field(min_length=1, max_length=32)
    agent_client: AgentClient | None = None

    def admitted_tools(self, client_id):
        """The routes a verified identity of this binding may call: the agent's own, the rest to the binding client."""
        agent = self.agent_client
        if agent is not None and client_id == agent.client_id:
            return tuple(tool for tool in self.tools if tool.name in agent.tools)
        if client_id == self.client_id:
            return tuple(tool for tool in self.tools if agent is None or tool.name not in agent.tools)
        return ()

    def scopes_of(self, client_id):
        """Return the scopes required of a client ID: the agent client's, or the binding's."""
        agent = self.agent_client
        return agent.required_scopes if agent is not None and client_id == agent.client_id else self.required_scopes

    @model_validator(mode="after")
    def exact_application(self):
        """Refuse an allocation for another application or environment, or one naming a user or principal."""
        if self.allocation.application != self.application_ref \
                or self.allocation.environment != self.environment \
                or self.allocation.agent_ref != self.agent_ref \
                or not self.allocation.policy_ref:
            raise ValueError("Allocation identity must come from the approved client binding")
        if any(value is not None for value in (
            self.allocation.user_ref, self.allocation.principal_ref, self.allocation.trace_ref)):
            raise ValueError("Machine bindings cannot pre-authorize user identity or request traces")
        if (self.projection.application_ref, self.projection.environment, self.projection.scope_ref) != (
            self.application_ref, self.environment, self.scope_ref) \
                or self.resource_ref not in self.projection.resource_refs \
                or "aws:shared-gateway" not in self.projection.permitted_sources:
            raise ValueError("Gateway projection must bind the exact approved application and source")
        if not {"initialize", "notifications.initialized", "ping", "tools.list", "tools.call"}.issubset(
                self.projection.permitted_operations):
            raise ValueError("Gateway feed must authorize every emitted closed native trace operation")
        if self.gateway_component.kind != "gateway" or len({t.name for t in self.tools}) != len(self.tools):
            raise ValueError("Gateway component and tool routes must be unambiguous")
        if not _exact_scopes(self.required_scopes) or (
                self.agent_client is not None and not _exact_scopes(self.agent_client.required_scopes)):
            raise ValueError("OAuth scopes must be exact and unique")
        if self.agent_client is not None and (
                self.agent_client.client_id == self.client_id
                or len(set(self.agent_client.tools)) != len(self.agent_client.tools)
                or not set(self.agent_client.tools) < {tool.name for tool in self.tools}):
            raise ValueError("The agent client must be its own identity on a strict subset of the binding's routes")
        for tool in self.tools:  # the ceiling is checked against Control's single request limit per call
            components = (self.gateway_component, *tool.components)
            if len({c.component_ref for c in components}) != len(components):
                raise ValueError("Request component identities must be unique")
        if self.ledger_table_arn == self.correlation_table_arn \
                or self.projection.table_arn in {self.ledger_table_arn, self.correlation_table_arn}:
            raise ValueError("Ledger, correlation and observation tables have distinct owner contracts")
        return self


# The shared Gateway's whole configuration: native resources and client bindings.
class SharedGatewayConfiguration(ImmutableSchema):
    schema_version: Literal["aigp.shared-gateway.v1"] = "aigp.shared-gateway.v1"
    account_id: str = Field(pattern=r"^[0-9]{12}$")
    region: str = Field(pattern=r"^[a-z]{2}-[a-z]+-[0-9]+$")
    gateway_arn: str = Field(pattern=r"^arn:aws:bedrock-agentcore:[a-z0-9-]+:[0-9]{12}:gateway/[A-Za-z0-9_-]+$")
    issuer: str = Field(pattern=r"^https://cognito-idp\.[a-z0-9-]+\.amazonaws\.com/[a-z0-9-]+_[A-Za-z0-9]+$")
    routing_table_arn: TableArn
    # Account and LoB counters total across clients here; absent keeps them per client ledger.
    shared_ledger_table_arn: TableArn | None = None
    clients: tuple[SharedGatewayClient, ...] = Field(min_length=1, max_length=64)
    # TTL invariant (T7): the correlation outlives the settlement lease, checked at config time.
    correlation_ttl_seconds: int = Field(default=900, ge=MIN_CORRELATION_TTL_SECONDS, le=3600, strict=True)

    @model_validator(mode="after")
    def immutable_native_targets(self):
        """Refuse native ARNs outside the configured account and Region."""
        prefix = f":{self.region}:{self.account_id}:"
        if prefix not in self.gateway_arn or prefix not in self.routing_table_arn \
                or cognito_pool(self.issuer).region != self.region:
            raise ValueError("Shared Gateway resources and issuer must match its approved AWS target")
        # T8.3: a machine (agent) client names one binding; a binding client (the Console sign-in client) may sit in
        # several bindings whose routes are disjoint, because the route a call names picks its binding.
        machines = [client.agent_client.client_id for client in self.clients if client.agent_client is not None]
        callers = {client.client_id for client in self.clients}
        scopes = {client.scope_ref for client in self.clients}
        if len(set(machines)) != len(machines) or set(machines) & callers or len(scopes) != len(self.clients) \
                or scopes & (callers | set(machines)):
            raise ValueError("Machine identities and application scopes must be unique")
        for caller in callers:
            names = [tool.name for client in self.clients if client.client_id == caller
                     for tool in client.admitted_tools(caller)]
            if len(set(names)) != len(names):
                raise ValueError("A client in several bindings needs disjoint routes in each")
        tables = [self.routing_table_arn, *filter(None, [self.shared_ledger_table_arn])]
        for client in self.clients:
            tables.extend((client.ledger_table_arn, client.correlation_table_arn, client.projection.table_arn))
            if client.resource_ref != self.gateway_arn:
                raise ValueError("Application traffic must bind this exact shared Gateway")
        if len(set(tables)) != len(tables) or any(prefix not in arn for arn in tables):
            raise ValueError("Application state tables must be isolated in the approved account and Region")
        return self

    def binding_key(self, client):
        """The key of a binding's state (ledgers, correlations, route records, observations, Gateway head; T8.3):
        its client ID while that names one binding, so a single binding keeps the keys written before T8.3, else
        its scope_ref."""
        return client.client_id if [c.client_id for c in self.clients].count(client.client_id) == 1 else client.scope_ref

    def binding(self, key):
        """The one binding a state key names: its binding key, a client ID that names one binding, or its scope_ref.
        Anything else is None, so the caller refuses (fail closed)."""
        found = [client for client in self.clients if client.client_id == key] \
            or [client for client in self.clients if client.scope_ref == key]
        return found[0] if len(found) == 1 else None


# GetGateway output fields that UpdateGateway accepts back unchanged.
UPDATE_GATEWAY_FIELDS = (
    "name", "description", "roleArn", "protocolType", "protocolConfiguration", "authorizerType",
    "authorizerConfiguration", "kmsKeyArn", "customTransformConfiguration", "interceptorConfigurations",
    "policyEngineConfiguration", "exceptionLevel", "wafConfiguration",
)
FunctionVersionArn = re.compile(r"^arn:aws:lambda:[a-z0-9-]+:[0-9]{12}:function:[A-Za-z0-9_-]+:[0-9]+$")


def interceptor_update_request(current: dict, *, request_arn: str, response_arn: str) -> dict:
    """Read, modify, write back: UpdateGateway replaces the whole configuration.

    The request and response functions roll together (G-11): a plan that moves
    only one of them is refused before any write.
    """
    if not isinstance(current, dict) or not isinstance(current.get("gatewayId"), str):
        raise ValueError("UpdateGateway needs the current GetGateway read-back")
    if not FunctionVersionArn.fullmatch(request_arn) or not FunctionVersionArn.fullmatch(response_arn):
        raise ValueError("Interceptors must be published, version-qualified functions")
    plan = {"gatewayIdentifier": current["gatewayId"]}
    plan.update({name: copy.deepcopy(current[name]) for name in UPDATE_GATEWAY_FIELDS if name in current})
    moved = {}
    for entry in plan.get("interceptorConfigurations", ()):
        points = tuple(entry.get("interceptionPoints", ()))
        if points not in (("REQUEST",), ("RESPONSE",)):
            continue
        target = request_arn if points == ("REQUEST",) else response_arn
        function = entry["interceptor"]["lambda"]
        moved[points[0]] = function.get("arn") != target
        function["arn"] = target
    if set(moved) != {"REQUEST", "RESPONSE"}:
        raise ValueError("The Gateway must carry exactly one request and one response interceptor")
    if moved["REQUEST"] != moved["RESPONSE"]:
        raise ValueError("Request and response interceptor versions must change together")
    return plan


def client_configuration_digest(configuration, client):
    """The client's approved configuration alone: onboarding another client never changes it (T1)."""
    return content_digest({"gateway": configuration.model_dump(mode="json", exclude={"clients"}),
                           "client": client.model_dump(mode="json")})


def client_version(configuration, client, enforced):
    """Per-client config version (T1): the client's configuration plus the enforced bundle and catalog.

    CTL-1's outbox writes the same value into the GatewayHead, so a new bundle or
    catalog advances every client to N and keeps N-1 for in-flight responses.
    """
    return content_digest({"client": client_configuration_digest(configuration, client),
                           "enforced": enforced.model_dump(mode="json")})


def client_versions(configuration, enforced):
    """Every approved client's version N under ``enforced``. The one function both sides use: the outbox writes these
    into the Gateway head and the interceptor admits only a version the head holds (``_admit``)."""
    return {configuration.binding_key(client): client_version(configuration, client, enforced) for client in configuration.clients}
