"""``ControlCatalog`` v1: the typed detail behind a ``ControlBundle``'s catalog ARNs.

Schema only. ``ControlBundle`` v1 is frozen (X-0), so the model routes, the
tool, MCP server and retrieval entries and the hub CI and CD baseline live in
this companion document. It binds one bundle by ``bundle_ref`` and
``bundle_digest``; every ARN it names must also be in that bundle's
``catalog_arns``. Control validates both before Enforce; Build and Execution
read them view only.
"""

from __future__ import annotations

import re
from enum import StrEnum
from typing import Literal

from pydantic import Field, model_validator

from agentic_harness.shared.contracts import ImmutableSchema

CONTROL_CATALOG_SCHEMA = "aigp.control-catalog.v1"
ARN_PATTERN = r"^arn:aws[a-z-]*:[a-z0-9-]+:[a-z0-9-]*:[0-9]{0,12}:.+$"
_REF = Field(min_length=1, max_length=512)
_ARN = Field(pattern=ARN_PATTERN, max_length=2048)
_REGION = Field(pattern=r"^[a-z]{2}(-gov)?-[a-z]+-[0-9]$")


def _unique(name: str, values: tuple[object, ...]) -> None:
    if len(values) != len(set(values)):
        raise ValueError(f"{name} entries must be unique")


class CatalogLevel(StrEnum):
    HUB = "hub"
    SPOKE = "spoke"


class RouteTrigger(StrEnum):
    """Deprecated (``deprecations.toml``): the values of the legacy ``ModelRoute.switch_on``. Rule R4 now lives
    only in ``GatewayFallback.status_codes``."""

    THROTTLING = "throttling"
    SERVER_ERROR = "server_error"
    GUARDRAIL_BLOCK = "guardrail_block"  # named so it can be refused explicitly


class FallbackError(StrEnum):
    """Connection-level or routing conditions the Gateway falls back on (GatewayRule ``TriggerOn.Errors``)."""

    CONNECTION_ERROR = "CONNECTION_ERROR"
    FIRST_BYTE_TIMEOUT = "FIRST_BYTE_TIMEOUT"
    UNROUTABLE = "UNROUTABLE"


class CircuitBreakerMode(StrEnum):
    ENABLED = "ENABLED"
    DISABLED = "DISABLED"


class GatewayFallback(ImmutableSchema):
    """The native Gateway fallback of one route (``AWS::BedrockAgentCore::GatewayRule`` ``StaticRoute.Fallback``):
    the primary's triggers, its first-byte timeout and the circuit breaker. The Gateway walks the chain; the agent
    calls only its primary, so nothing retries twice."""

    status_codes: tuple[str, ...] = Field(min_length=1, max_length=10)
    errors: tuple[FallbackError, ...] = Field(min_length=1, max_length=3)
    first_byte_timeout_ms: int = Field(ge=50, le=900_000)
    circuit_breaker: CircuitBreakerMode

    @model_validator(mode="after")
    def _check(self) -> GatewayFallback:
        _unique("status_codes", self.status_codes)
        _unique("errors", self.errors)
        if any(re.fullmatch(r"[45]([0-9]{2}|XX)", code) is None for code in self.status_codes):
            raise ValueError("fallback status codes are 4xx or 5xx codes or classes (429, 5XX)")
        return self


class ModelRoute(ImmutableSchema):
    """One catalog model as a Gateway inference-target route."""

    model_id: str = _REF
    region: str = _REGION
    inference_profile_arn: str = _ARN  # the tagged application inference profile
    source_profile_arn: str = _ARN  # the system profile it copies
    destination_model_arns: tuple[str, ...] = Field(min_length=1)
    use_case_ref: str = _REF  # expected `aigp:use-case` tag
    lob_ref: str = _REF  # expected `aigp:lob` tag
    fallback_profile_arn: str | None = Field(default=None, pattern=ARN_PATTERN)
    gateway_fallback: GatewayFallback | None = None  # how the Gateway applies the fallback (native GatewayRule)
    # Deprecated (deprecations.toml "client-side-model-route-switching"): read from old signed catalogs, never
    # written or used. The native Gateway fallback (owner decision A) replaced client-side switching.
    switch_on: tuple[RouteTrigger, ...] | None = Field(default=None, exclude=True, deprecated="use gateway_fallback")
    max_switches: int | None = Field(default=None, ge=0, exclude=True, deprecated="use gateway_fallback")

    @model_validator(mode="after")
    def _check(self) -> ModelRoute:
        _unique("destination_model_arns", self.destination_model_arns)
        if self.fallback_profile_arn == self.inference_profile_arn:
            raise ValueError("the fallback must differ from the primary")
        if self.gateway_fallback is not None:
            if self.fallback_profile_arn is None:
                raise ValueError("a Gateway fallback needs the route's fallback")
            # Rule R4: switch on 429 (throttling) or a 5xx only, never on another 4xx and never on a Guardrail block.
            for code in self.gateway_fallback.status_codes:
                if code != "429" and not code.startswith("5"):
                    raise ValueError(f"fallback status {code} is not a throttle or a server error (R4)")
        return self


class FallbackDrill(ImmutableSchema):
    """A non-production fallback proof (acceptance E5): each stage's drill alias (``model_alias_pattern``, kind
    ``drill``) goes to the route's primary target pinned to ``unservable_model`` (a model that target cannot serve),
    so the primary attempt fails with what ``trigger_on`` names and the route's fallback serves. Never in a
    production hub."""

    model_id: str = _REF  # the ModelRoute whose targets and fallback chain the drill uses
    unservable_model: str = Field(pattern=r"^[a-zA-Z0-9][a-zA-Z0-9._:-]*$", max_length=2048)
    trigger_on: GatewayFallback


class GuardrailStrength(StrEnum):
    LOW = "LOW"
    MEDIUM = "MEDIUM"
    HIGH = "HIGH"


class GuardrailDefinition(ImmutableSchema):
    """The content filter of every use-case Guardrail the hub's kits create (``AWS::Bedrock::Guardrail``): the hub
    owns it, and each kit takes it from the published catalog, never from its own template."""

    prompt_attack_input_strength: GuardrailStrength  # PROMPT_ATTACK filters input only (output strength NONE)
    # HATE, INSULTS, SEXUAL, VIOLENCE and MISCONDUCT on input and output; None (hubs before T7.2): no content filters
    content_filter_strength: GuardrailStrength | None = None


class ToolKind(StrEnum):
    LAMBDA = "lambda"
    RETRIEVAL = "retrieval"


class DataClassification(StrEnum):
    PUBLIC = "public"
    INTERNAL = "internal"
    CONFIDENTIAL = "confidential"
    RESTRICTED = "restricted"


class ToolEntry(ImmutableSchema):
    tool_id: str = _REF
    kind: ToolKind
    target_arn: str = _ARN
    data_classification: DataClassification


class PolicyEngine(StrEnum):
    CEDAR = "cedar"
    DOGWOOD = "dogwood"


class ToolPolicyRef(ImmutableSchema):
    tool_name: str = _REF
    engine: PolicyEngine
    policy_ref: str = _REF


class RegistryLifecycle(StrEnum):
    DRAFT = "draft"
    APPROVED = "approved"
    DEPRECATED = "deprecated"


class McpServerEntry(ImmutableSchema):
    """A shared (hub) or spoke-owned MCP server, addressed by ARN or endpoint."""

    server_id: str = _REF
    level: CatalogLevel
    server_arn: str | None = Field(default=None, pattern=ARN_PATTERN)
    endpoint: str | None = Field(default=None, pattern=r"^https://[^\s/]+(/\S*)?$", max_length=2048)
    tool_policies: tuple[ToolPolicyRef, ...] = Field(min_length=1)
    registry_record_arn: str = _ARN
    lifecycle: RegistryLifecycle = RegistryLifecycle.APPROVED
    allowed_spoke_refs: tuple[str, ...] = ()
    allowed_use_case_refs: tuple[str, ...] = ()

    @model_validator(mode="after")
    def _check(self) -> McpServerEntry:
        if (self.server_arn is None) == (self.endpoint is None):
            raise ValueError("an MCP server names exactly one of server_arn or endpoint")
        _unique("tool_policies", tuple(item.tool_name for item in self.tool_policies))
        _unique("allowed_spoke_refs", self.allowed_spoke_refs)
        _unique("allowed_use_case_refs", self.allowed_use_case_refs)
        return self


class CiGate(StrEnum):
    TESTS = "tests"
    CONTRACTS = "contracts"
    CONFIG = "config"
    SECURITY = "security"
    IAM_ANALYSIS = "iam_analysis"
    EVALUATIONS = "evaluations"


class EvidenceRequirement(ImmutableSchema):
    """One piece of evidence Control requires before a release (T7.9, decision 12 rows 2 and 7). Build reads the list
    before it builds and submits the evidence; the Controller sees each item green, yellow or red and decides."""

    item_ref: str = _REF
    kind: Literal["ci_gate", "evaluation", "guardrail", "iam_report", "docs"]
    green: str = Field(min_length=1, max_length=512)  # what present and passed means for this item
    yellow: str = Field(min_length=1, max_length=512)  # present, partial or stale
    red: str = Field(min_length=1, max_length=512)  # missing or failed
    max_age_hours: int | None = Field(default=None, ge=1, le=8760)  # passed evidence older than this shows yellow


class CiCdBaseline(ImmutableSchema):
    """The hub's minimum CI and CD steps; spokes add or tighten, never remove (CTL-2)."""

    ci_required_gates: tuple[CiGate, ...] = Field(min_length=1)
    packaging_required: Literal[True] = True
    signing_required: Literal[True] = True
    cd_stages: tuple[str, ...] = Field(min_length=1)
    flow_steps: tuple[str, ...] = Field(min_length=1)
    promotion_approval_required: Literal[True]
    rollback_rule_ref: str = _REF
    retirement_rule_ref: str = _REF
    required_evidence: tuple[EvidenceRequirement, ...] = Field(default=(), max_length=64)

    @model_validator(mode="after")
    def _check(self) -> CiCdBaseline:
        for name in ("ci_required_gates", "cd_stages", "flow_steps"):
            _unique(name, getattr(self, name))
        _unique("required_evidence", tuple(item.item_ref for item in self.required_evidence))
        if any(not item.isidentifier() for item in (*self.cd_stages, *self.flow_steps)):
            raise ValueError("stage and flow step names must be simple identifiers")
        return self


class ControlCatalog(ImmutableSchema):
    """The approved models, tools and MCP servers of one bundle, plus the hub CI and CD baseline."""

    schema_version: Literal["aigp.control-catalog.v1"] = CONTROL_CATALOG_SCHEMA
    bundle_ref: str = _REF
    bundle_digest: str = Field(pattern=r"^sha256:[0-9a-f]{64}$")
    level: CatalogLevel
    allowed_regions: tuple[str, ...] = ()
    models: tuple[ModelRoute, ...] = ()
    tools: tuple[ToolEntry, ...] = ()
    mcp_servers: tuple[McpServerEntry, ...] = ()
    ci_cd: CiCdBaseline | None = None  # at a spoke: the hub baseline plus its added or tightened steps
    picks: tuple[str, ...] = ()  # spoke only: the hub model, tool and MCP server IDs it may use (F14)
    fallback_drills: tuple[FallbackDrill, ...] = ()  # hub only, non-production profiles only
    # The stage-scoped model alias an agent requests and one GatewayRule matches: "{use_case}", "{stage}", "{kind}"
    # (primary or drill) and "{model_id}" (the route's model, last, so the SDK keeps the model family's wire format).
    model_alias_pattern: str | None = Field(default=None, max_length=256)
    guardrail: GuardrailDefinition | None = None  # hub only: the use-case Guardrail definition its kits create

    @model_validator(mode="after")
    def _check(self) -> ControlCatalog:
        _unique("allowed_regions", self.allowed_regions)
        _unique("models", tuple(item.model_id for item in self.models))
        _unique("tools", tuple(item.tool_id for item in self.tools))
        _unique("mcp_servers", tuple(item.server_id for item in self.mcp_servers))
        _unique("picks", self.picks)
        _unique("fallback_drills", tuple(item.model_id for item in self.fallback_drills))
        routes = {item.model_id: item for item in self.models}
        for drill in self.fallback_drills:
            route = routes.get(drill.model_id)
            if route is None or route.gateway_fallback is None:
                raise ValueError(f"the drill of {drill.model_id} names no route with a Gateway fallback")
            if drill.unservable_model in routes:
                raise ValueError(f"the drill of {drill.model_id} must not pin a catalog model")
        if any(route.gateway_fallback for route in self.models) or self.fallback_drills:
            pattern = self.model_alias_pattern or ""
            if not pattern.endswith(".{model_id}") or any(
                    f"{{{name}}}" not in pattern for name in ("use_case", "stage", "kind")):
                raise ValueError("a Gateway fallback needs model_alias_pattern with {use_case}, {stage}, {kind} and "
                                 "a final .{model_id}")
            self.model_alias("use-case:x", "dev", "primary", "m")  # the pattern formats to a safe alias
        if any(item.level is not self.level for item in self.mcp_servers):
            raise ValueError("MCP server entries carry their catalog's level")
        if self.level is CatalogLevel.HUB:
            if not self.allowed_regions or self.ci_cd is None or self.picks:
                raise ValueError("a hub catalog sets allowed_regions and the CI and CD baseline, and picks nothing")
        elif self.allowed_regions or self.models or self.tools or self.guardrail:
            raise ValueError("a spoke catalog only adds MCP servers, picks and CI and CD steps; the rest is the hub's")
        return self

    def model_alias(self, use_case_ref: str, stage: str, kind: Literal["primary", "drill"], model_id: str) -> str:
        """The stage-scoped alias of one route: never a catalog model ID and never a glob, so each GatewayRule's
        ``matchModels`` (StringEquals) matches only its own stage's requests."""

        if self.model_alias_pattern is None:
            raise ValueError("the catalog has no model_alias_pattern")
        alias = self.model_alias_pattern.format(use_case=use_case_ref.rsplit(":", 1)[-1], stage=stage, kind=kind,
                                                model_id=model_id)
        if re.fullmatch(r"[a-zA-Z0-9][a-zA-Z0-9._:-]{0,255}", alias) is None or alias == model_id:
            raise ValueError(f"model alias {alias!r} is not a safe literal alias")
        return alias

    def named_arns(self) -> tuple[str, ...]:
        """Every ARN this catalog names, in a stable order."""

        arns: list[str] = []
        for model in self.models:
            arns += [model.inference_profile_arn, model.source_profile_arn]
            arns += [model.fallback_profile_arn] if model.fallback_profile_arn else []
        arns += [tool.target_arn for tool in self.tools]
        for server in self.mcp_servers:
            arns += [server.registry_record_arn] + ([server.server_arn] if server.server_arn else [])
        return tuple(dict.fromkeys(arns))


__all__ = [
    "ARN_PATTERN",
    "CONTROL_CATALOG_SCHEMA",
    "CatalogLevel",
    "CiCdBaseline",
    "CiGate",
    "CircuitBreakerMode",
    "ControlCatalog",
    "DataClassification",
    "EvidenceRequirement",
    "FallbackDrill",
    "FallbackError",
    "GatewayFallback",
    "GuardrailDefinition",
    "GuardrailStrength",
    "McpServerEntry",
    "ModelRoute",
    "PolicyEngine",
    "RegistryLifecycle",
    "RouteTrigger",
    "ToolEntry",
    "ToolKind",
    "ToolPolicyRef",
]
