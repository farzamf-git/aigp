"""CTL-3: the ControlCatalog v1 schema refuses unsafe routes, MCP entries and CI and CD baselines."""

from __future__ import annotations

import pytest
from pydantic import ValidationError

from agentic_harness.core.control_catalog import (
    CatalogLevel,
    CiCdBaseline,
    CiGate,
    ControlCatalog,
    McpServerEntry,
    ModelRoute,
    RouteTrigger,
)

PROFILE = "arn:aws:bedrock:us-west-2:111122223333:application-inference-profile/haiku"
FALLBACK = "arn:aws:bedrock:us-west-2:111122223333:application-inference-profile/opus"
SYSTEM = "arn:aws:bedrock:us-west-2:111122223333:inference-profile/us.anthropic.claude-haiku-5-5"
DESTINATION = "arn:aws:bedrock:us-east-1::foundation-model/anthropic.claude-haiku-5-5"
RECORD = "arn:aws:bedrock-agentcore:us-west-2:111122223333:registry/r/record/probe"
DIGEST = "sha256:" + "0" * 64


def route(**changes) -> ModelRoute:
    values = dict(model_id="us.anthropic.claude-haiku-5-5", region="us-west-2", inference_profile_arn=PROFILE,
                  source_profile_arn=SYSTEM, destination_model_arns=(DESTINATION,), use_case_ref="probe",
                  lob_ref="lob-a", fallback_profile_arn=FALLBACK)
    return ModelRoute(**{**values, **changes})


def baseline(**changes) -> CiCdBaseline:
    values = dict(ci_required_gates=(CiGate.TESTS,), cd_stages=("dev", "test", "prod"), flow_steps=("preflight", "apply"),
                  promotion_approval_required=True, rollback_rule_ref="rollback:v1", retirement_rule_ref="retire:v1")
    return CiCdBaseline(**{**values, **changes})


def test_legacy_switch_fields_are_read_but_never_written() -> None:
    legacy = route(switch_on=(RouteTrigger.THROTTLING, RouteTrigger.SERVER_ERROR), max_switches=1)
    assert "switch_on" not in legacy.model_dump() and "max_switches" not in legacy.model_dump()
    assert route(fallback_profile_arn=None).fallback_profile_arn is None


def test_every_model_has_its_destination_arns() -> None:
    with pytest.raises(ValidationError):
        route(destination_model_arns=())


@pytest.mark.parametrize("changes", [{"ci_required_gates": ()}, {"cd_stages": ()},
                                     {"promotion_approval_required": False}, {"flow_steps": ()}])
def test_hub_baseline_without_gate_stage_or_promotion_approval_is_refused(changes) -> None:
    with pytest.raises(ValidationError):
        baseline(**changes)


def test_mcp_server_names_one_address_and_per_tool_policies() -> None:
    policy = {"tool_name": "search", "engine": "cedar", "policy_ref": "policy:search@1"}
    entry = dict(server_id="probe", level="hub", registry_record_arn=RECORD, tool_policies=(policy,))
    assert McpServerEntry(**entry, endpoint="https://mcp.example.com/mcp").server_arn is None
    with pytest.raises(ValidationError, match="exactly one"):
        McpServerEntry(**entry)
    with pytest.raises(ValidationError):
        McpServerEntry(**{**entry, "tool_policies": ()}, endpoint="https://mcp.example.com")


def test_hub_and_spoke_catalog_shapes() -> None:
    hub = ControlCatalog(bundle_ref="hub@1", bundle_digest=DIGEST, level=CatalogLevel.HUB,
                         allowed_regions=("us-west-2",), models=(route(),), ci_cd=baseline())
    assert PROFILE in hub.named_arns() and FALLBACK in hub.named_arns()
    with pytest.raises(ValidationError, match="hub catalog"):
        ControlCatalog(bundle_ref="hub@1", bundle_digest=DIGEST, level="hub", allowed_regions=("us-west-2",))
    with pytest.raises(ValidationError, match="only adds MCP servers"):
        ControlCatalog(bundle_ref="spoke@1", bundle_digest=DIGEST, level="spoke", models=(route(),))


CHAIN = {"status_codes": ("429", "5XX"), "errors": ("CONNECTION_ERROR",), "first_byte_timeout_ms": 60000,
         "circuit_breaker": "ENABLED"}


def test_the_gateway_fallback_keeps_rule_r4_in_the_gateways_terms() -> None:
    assert route(gateway_fallback=CHAIN).gateway_fallback.status_codes == ("429", "5XX")
    with pytest.raises(ValidationError, match="R4"):
        route(gateway_fallback={**CHAIN, "status_codes": ("400",)})  # a 4xx other than 429 never switches
    with pytest.raises(ValidationError, match="needs the route's fallback"):
        route(fallback_profile_arn=None, gateway_fallback=CHAIN)
    with pytest.raises(ValidationError, match="4xx or 5xx"):
        route(gateway_fallback={**CHAIN, "status_codes": ("200",)})
    with pytest.raises(ValidationError):
        route(gateway_fallback={**CHAIN, "first_byte_timeout_ms": 10})


def test_a_fallback_drill_names_a_gateway_fallback_route_and_never_a_catalog_model() -> None:
    drill = {"model_id": "us.anthropic.claude-haiku-5-5", "unservable_model": "anthropic.claude-aigp-unservable",
             "trigger_on": {**CHAIN, "status_codes": ("400", "404"), "errors": ("UNROUTABLE",)}}
    pattern = "{use_case}-{stage}-{kind}.{model_id}"

    def hub(models, drills, alias_pattern=pattern):
        return ControlCatalog(bundle_ref="hub@1", bundle_digest=DIGEST, level=CatalogLevel.HUB,
                              allowed_regions=("us-west-2",), models=models, ci_cd=baseline(), fallback_drills=drills,
                              model_alias_pattern=alias_pattern)
    assert hub((route(gateway_fallback=CHAIN),), (drill,)).fallback_drills[0].trigger_on.errors[0] == "UNROUTABLE"
    with pytest.raises(ValidationError, match="no route with a Gateway fallback"):
        hub((route(),), (drill,))
    with pytest.raises(ValidationError, match="must not pin a catalog model"):
        hub((route(gateway_fallback=CHAIN),), ({**drill, "unservable_model": "us.anthropic.claude-haiku-5-5"},))


@pytest.mark.parametrize("pattern", [None, "{stage}-{kind}.{model_id}", "{use_case}-{stage}-{kind}", "{use_case}-*-{stage}-{kind}.{model_id}"])
def test_a_gateway_fallback_needs_a_safe_stage_scoped_alias_pattern(pattern) -> None:
    with pytest.raises(ValidationError):
        ControlCatalog(bundle_ref="hub@1", bundle_digest=DIGEST, level=CatalogLevel.HUB, allowed_regions=("us-west-2",),
                       models=(route(gateway_fallback=CHAIN),), ci_cd=baseline(), model_alias_pattern=pattern)


def test_stage_aliases_are_distinct_per_stage_and_kind_and_never_the_model_id() -> None:
    hub = ControlCatalog(bundle_ref="hub@1", bundle_digest=DIGEST, level=CatalogLevel.HUB, allowed_regions=("us-west-2",),
                         models=(route(gateway_fallback=CHAIN),), ci_cd=baseline(),
                         model_alias_pattern="{use_case}-{stage}-{kind}.{model_id}")
    model = "us.anthropic.claude-haiku-5-5"
    aliases = {hub.model_alias("use-case:probe", stage, kind, model)
               for stage in ("dev", "test", "prod") for kind in ("primary", "drill")}
    assert len(aliases) == 6 and model not in aliases
    assert hub.model_alias("use-case:probe", "dev", "primary", model) == f"probe-dev-primary.{model}"
