"""CTL-3: the bundle and its catalog are validated before Enforce (fake lookups, no network)."""
from __future__ import annotations

import boto3
import pytest
from botocore.stub import Stubber

from agentic_harness.core.control_bundle import (
    ControlBundle,
    IdentityRules,
    InterceptorRef,
    KeysStorageRules,
    ModelRequestLimits,
)
from agentic_harness.core.control_catalog import (
    CiCdBaseline,
    CiGate,
    ControlCatalog,
    McpServerEntry,
    ModelRoute,
)
from aigp_console_api.catalog_validation import (
    MODEL_LIMITS_FILE,
    CatalogRefused,
    ResourceFacts,
    assert_enforceable,
    validate_for_enforce,
)
from aigp_console_api.providers.aws.catalog_lookups import AwsCatalogLookups

ACCOUNT = "111122223333"
PROFILE = f"arn:aws:bedrock:us-west-2:{ACCOUNT}:application-inference-profile/haiku"
SYSTEM = f"arn:aws:bedrock:us-west-2:{ACCOUNT}:inference-profile/us.anthropic.claude-haiku-5-5"
DESTINATIONS = tuple(f"arn:aws:bedrock:{region}::foundation-model/anthropic.claude-haiku-5-5"
                     for region in ("us-east-1", "us-west-2"))
TOOL = f"arn:aws:lambda:us-west-2:{ACCOUNT}:function:probe-search-docs"
HUB_RECORD = f"arn:aws:bedrock-agentcore:us-west-2:{ACCOUNT}:registry/r/record/shared"
SPOKE_RECORD = f"arn:aws:bedrock-agentcore:us-west-2:{ACCOUNT}:registry/r/record/own"
KEY = f"arn:aws:kms:us-west-2:{ACCOUNT}:key/1234abcd-12ab-34cd-56ef-1234567890ab"
INTERCEPTOR = f"arn:aws:lambda:us-west-2:{ACCOUNT}:function:request-interceptor:7"
TAGS = {"aigp:use-case": "probe", "aigp:lob": "lob-a"}
KEYS = KeysStorageRules(kms_key_arns=(KEY,), key_policy_pattern_ref="key-policy:v1",
                        encryption_required_resource_types=("AWS::S3::Bucket",), retention_days=7)


class FakeLookups:
    def __init__(self, *extra: str, **overrides: ResourceFacts):
        self.calls: list[str] = []
        self.known = {arn: ResourceFacts(arn=arn, region=arn.split(":")[3],
                                         registry_status="APPROVED" if "/record/" in arn else None)
                      for arn in (SYSTEM, TOOL, HUB_RECORD, SPOKE_RECORD, KEY, *extra)}
        self.known[PROFILE] = ResourceFacts(arn=PROFILE, region="us-west-2", tags=TAGS, destination_arns=DESTINATIONS)
        self.known[INTERCEPTOR] = ResourceFacts(arn=INTERCEPTOR, region="us-west-2", code_sha256="c" * 44,
                                                reserved_concurrency=16)
        self.known.update(overrides)

    def describe(self, arn):
        self.calls.append(arn)
        return self.known.get(arn)


def mcp(server_id, level, record, **changes):
    return McpServerEntry(server_id=server_id, level=level, registry_record_arn=record,
        endpoint=f"https://{server_id}.example.com/mcp",
        tool_policies=({"tool_name": "lookup", "engine": "cedar", "policy_ref": f"policy:{server_id}@1"},), **changes)


def hub_pair(*, gates=(CiGate.TESTS, CiGate.EVALUATIONS), evaluation_refs=("evaluation:mandatory@1",),
             catalog_arns=(PROFILE, SYSTEM, TOOL, HUB_RECORD), keys=KEYS, **bundle_changes):
    bundle = ControlBundle(bundle_id="hub", version=1, scope_ref="scope:hub", stages=("dev", "test", "prod"),
        catalog_arns=catalog_arns, evaluation_refs=evaluation_refs, keys_storage=keys, **bundle_changes)
    catalog = ControlCatalog(bundle_ref=bundle.ref, bundle_digest=bundle.digest, level="hub",
        allowed_regions=("us-west-2",),
        models=(ModelRoute(model_id="us.anthropic.claude-haiku-5-5", region="us-west-2",
            inference_profile_arn=PROFILE, source_profile_arn=SYSTEM, destination_model_arns=DESTINATIONS,
            use_case_ref="probe", lob_ref="lob-a"),),
        tools=({"tool_id": "search_docs", "kind": "retrieval", "target_arn": TOOL, "data_classification": "internal"},),
        mcp_servers=(mcp("shared", "hub", HUB_RECORD),),
        ci_cd=CiCdBaseline(ci_required_gates=gates, cd_stages=("dev", "test", "prod"), flow_steps=("preflight", "apply"),
            promotion_approval_required=True, rollback_rule_ref="rollback:v1", retirement_rule_ref="retire:v1"))
    return bundle, catalog


def spoke_pair(hub_bundle, *servers):
    bundle = ControlBundle(bundle_id="spoke-a", version=1, scope_ref="scope:spoke-a", hub_ref=hub_bundle.ref,
        catalog_arns=tuple(server.registry_record_arn for server in servers),
        evaluation_refs=("evaluation:mandatory@1",))
    return bundle, ControlCatalog(bundle_ref=bundle.ref, bundle_digest=bundle.digest, level="spoke", mcp_servers=servers)


def reasons(findings):
    return " | ".join(item.reason for item in findings)


def test_valid_hub_pair_passes_and_looks_each_arn_up_once():
    bundle, catalog = hub_pair(interceptors=(InterceptorRef(function_arn=INTERCEPTOR, code_sha256="c" * 44),))
    lookups = FakeLookups()
    assert validate_for_enforce(bundle, catalog, lookups=lookups) == ()
    assert len(lookups.calls) == len(set(lookups.calls))


@pytest.mark.parametrize(("arn", "reason"), [
    ("arn:aws:bedrock:us-west-2:not-an-account:foundation-model/x", "malformed ARN"),
    ("arn:aws:bedrock:eu-west-1::foundation-model/anthropic.claude", "Region eu-west-1 is not allowed"),
    ("arn:aws:bedrock:us-west-2::foundation-model/absent", "resource does not exist"),
])
def test_malformed_disallowed_region_and_missing_resource_refuse_enforce(arn, reason):
    bundle, catalog = hub_pair(catalog_arns=(PROFILE, SYSTEM, TOOL, HUB_RECORD, arn))
    with pytest.raises(CatalogRefused, match=reason):
        assert_enforceable(bundle, catalog, lookups=FakeLookups())


def test_lookup_errors_raise_instead_of_reading_as_absent():
    class Broken(FakeLookups):
        def describe(self, arn):
            raise RuntimeError("throttled")
    with pytest.raises(RuntimeError):
        validate_for_enforce(*hub_pair(), lookups=Broken())


def test_empty_evaluation_set_fails_only_when_evaluations_are_on():
    assert "cannot be empty" in reasons(validate_for_enforce(*hub_pair(evaluation_refs=()), lookups=FakeLookups()))
    assert validate_for_enforce(*hub_pair(gates=(CiGate.TESTS,), evaluation_refs=()), lookups=FakeLookups()) == ()


def test_model_destinations_and_tags_come_from_the_profile_lookup():
    wrong = ResourceFacts(arn=PROFILE, region="us-west-2", tags={"aigp:lob": "lob-a"}, destination_arns=DESTINATIONS[:1])
    found = reasons(validate_for_enforce(*hub_pair(), lookups=FakeLookups(**{PROFILE: wrong})))
    assert "destinations differ" in found and "aigp:use-case" in found


def request_limits(max_tokens):
    return ModelRequestLimits(system_chars=1024, history_turns=6, history_turn_chars=8000, documents=4,
                              document_chars=20000, request_turn_chars=90000, max_tokens=max_tokens,
                              temperature_max=1.0)


def test_a_hub_sent_straight_to_the_api_meets_each_models_limits():
    # DR32 at activation: the same check (and file) hub-publish runs, so the API refuses what the tool refuses.
    import yaml

    floor = yaml.safe_load(MODEL_LIMITS_FILE.read_text())["models"]["claude-haiku-5-5"]["min_max_tokens"]
    assert validate_for_enforce(*hub_pair(model_request=request_limits(floor)), lookups=FakeLookups()) == ()
    with pytest.raises(CatalogRefused, match=f"max_tokens {floor - 1} is outside .*claude-haiku-5-5's {floor}") as low:
        assert_enforceable(*hub_pair(model_request=request_limits(floor - 1)), lookups=FakeLookups())
    assert low.value.findings[0].path == "bundle.model_request.max_tokens"
    bundle, catalog = hub_pair()
    unknown = catalog.model_copy(update={"models": (catalog.models[0].model_copy(
        update={"model_id": "us.anthropic.claude-unlisted"}),)})
    assert "claude-unlisted has no limits" in reasons(validate_for_enforce(bundle, unknown, lookups=FakeLookups()))


def test_catalog_entries_must_be_listed_in_the_bundle_and_bound_by_digest():
    bundle, catalog = hub_pair(catalog_arns=(PROFILE, SYSTEM, HUB_RECORD))
    assert f"{TOOL} is not in the bundle" in reasons(validate_for_enforce(bundle, catalog, lookups=FakeLookups()))
    other, _ = hub_pair(evaluation_refs=("evaluation:other@1",))
    assert "another bundle" in reasons(validate_for_enforce(other, catalog, lookups=FakeLookups()))


def test_spoke_mcp_entry_adds_but_never_contradicts_or_leaves_its_scope():
    hub = hub_pair()
    own = mcp("own", "spoke", SPOKE_RECORD, allowed_spoke_refs=("scope:spoke-a",))
    assert validate_for_enforce(*spoke_pair(hub[0], own), lookups=FakeLookups(), hub=hub) == ()
    clash = mcp("shared", "spoke", SPOKE_RECORD, allowed_spoke_refs=("scope:spoke-a",))
    assert "contradicts hub server" in reasons(validate_for_enforce(*spoke_pair(hub[0], clash), lookups=FakeLookups(), hub=hub))
    outside = mcp("own", "spoke", SPOKE_RECORD, allowed_spoke_refs=("scope:spoke-b",))
    assert "its own spoke" in reasons(validate_for_enforce(*spoke_pair(hub[0], outside), lookups=FakeLookups(), hub=hub))
    with pytest.raises(CatalogRefused, match="loaded hub"):
        validate_for_enforce(*spoke_pair(hub[0], own), lookups=FakeLookups(), hub=None)


def test_interceptor_identity_and_key_rules():
    bundle, catalog = hub_pair(interceptors=(InterceptorRef(function_arn=INTERCEPTOR, code_sha256="d" * 44),),
        identity=IdentityRules(on_behalf_of_allowed=True, approved_idp_refs=("issuer-without-scheme",)),
        keys=KeysStorageRules(kms_key_arns=(KEY,)))
    found = reasons(validate_for_enforce(bundle, catalog, lookups=FakeLookups()))
    for reason in ("CodeSha256 differs", "principal_ref", "https issuer", "KMS baseline"):
        assert reason in found


def test_aws_lookups_use_read_only_calls_and_map_not_found_to_absent():
    bedrock = boto3.client("bedrock", region_name="us-west-2", aws_access_key_id="x", aws_secret_access_key="x")
    stub = Stubber(bedrock)
    stub.add_response("get_inference_profile", {"inferenceProfileName": "haiku", "inferenceProfileArn": PROFILE,
        "inferenceProfileId": "haiku", "status": "ACTIVE", "type": "APPLICATION",
        "models": [{"modelArn": arn} for arn in DESTINATIONS]}, {"inferenceProfileIdentifier": PROFILE})
    stub.add_response("list_tags_for_resource", {"tags": [{"key": k, "value": v} for k, v in TAGS.items()]},
                      {"resourceARN": PROFILE})
    stub.add_client_error("get_foundation_model", "ResourceNotFoundException")
    with stub:
        lookups = AwsCatalogLookups(client_factory=lambda service, region: bedrock)
        facts = lookups.describe(PROFILE)
        assert facts.destination_arns == DESTINATIONS and dict(facts.tags) == TAGS
        assert lookups.describe(DESTINATIONS[0]) is None
    with pytest.raises(LookupError):
        lookups.describe("arn:aws:s3:::some-bucket")


def test_interceptor_without_enough_reserved_concurrency_is_refused():
    bundle, catalog = hub_pair(interceptors=(InterceptorRef(function_arn=INTERCEPTOR, code_sha256="c" * 44),))
    low = ResourceFacts(arn=INTERCEPTOR, region="us-west-2", code_sha256="c" * 44, reserved_concurrency=8)
    for facts in (low, low.model_copy(update={"reserved_concurrency": None})):
        lookups = FakeLookups()
        lookups.known[INTERCEPTOR] = facts
        assert "reserves under 16" in reasons(validate_for_enforce(bundle, catalog, lookups=lookups))


def test_aws_lookup_reads_the_interceptor_version_and_its_reserved_concurrency():
    client = boto3.client("lambda", region_name="us-west-2", aws_access_key_id="x", aws_secret_access_key="x")
    stub = Stubber(client)
    stub.add_response("get_function_configuration", {"CodeSha256": "c" * 44, "Version": "7"},
                      {"FunctionName": "request-interceptor", "Qualifier": "7"})
    stub.add_response("get_function_concurrency", {"ReservedConcurrentExecutions": 16},
                      {"FunctionName": "request-interceptor"})
    with stub:
        facts = AwsCatalogLookups(client_factory=lambda service, region: client).describe(INTERCEPTOR)
    assert (facts.code_sha256, facts.reserved_concurrency) == ("c" * 44, 16)


def test_an_mcp_server_is_enforced_only_when_its_registry_record_is_approved():
    # The record's GetRegistryRecord status, not the catalog's self-declared lifecycle.
    draft = ResourceFacts(arn=HUB_RECORD, region="us-west-2", registry_status="PENDING_APPROVAL")
    assert "record not approved (PENDING_APPROVAL)" in reasons(
        validate_for_enforce(*hub_pair(), lookups=FakeLookups(**{HUB_RECORD: draft})))


def test_registry_record_arns_are_read_with_get_registry_record():
    class Registry:
        def get_record(self, registry_id, record_id):
            assert (registry_id, record_id) == ("r", "shared")
            return {"status": "APPROVED"}
    assert AwsCatalogLookups(registry=Registry()).describe(HUB_RECORD).registry_status == "APPROVED"
