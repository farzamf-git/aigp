"""Isolated rung: the BLD-5 kit generated and checked by BLD-1's generator (fakes for KMS and Access Analyzer).

The kit is an UPDATE of the probe-kit stack: same stack name, every probe logical ID kept, the
search_docs tool added. cfn-lint and cfn-guard run on the composed template when installed.
"""

from __future__ import annotations

import hashlib
import json
import re
import shutil
from pathlib import Path

import pytest
import yaml
from agentic_harness_delivery.cd.integrations.aws.kms_signing import AwsKmsManifestSigner
from agentic_harness_delivery.deployment.hookup_kit import (
    CfnLintGuardChecker,
    KeyMode,
    KitControlInputs,
    KitManifest,
    KitProfile,
    KitRefused,
    generate_kit,
    load_template,
)
from agentic_harness_delivery.iam.contracts import AwsCustomPolicyCheckResult

KIT = Path(__file__).parents[1] / "kit"
# T10.2 (the GuardrailVersion is retained on replacement and deletion, so the pinned version outlives a
# strength change); before it, T-obs-4 (the Memory's vended APPLICATION_LOGS delivery; this repository is now the
# template's upstream and agentic-harness pins the kit commit); before it, agentic-harness
# e2e-observability-mandate (the Runtime's vended APPLICATION_LOGS and TRACES delivery, its log
# group on the use-case key with retention and masking, the LogRetentionDays edition switch); before it,
# runtime-iss-pin (the Runtime role's GetWorkloadAccessTokenForJWT pinned to the pool issuer, an explicit Deny on
# InvokeAgentRuntimeForUser); before it, conversation-id (the Runtime header allowlist, Track B); before it,
# fix/kb-ingestion-after-stack (the data source reads docs/ only); before it,
# runtime-gateway-token-vault (the Runtime role and env for the Token Vault M2M Gateway token); before
# it, single-owner-control-values (the Guardrail filter and the Memory expiry come from the Control bundle;
# before it, gateway-native-model-fallback: the kit's GatewayRule, native Gateway model fallback, rule R4):
# before it, t72-guardrail-content-filters (content filters and a GuardrailVersion, agentic-harness T7.2):
# re-copy and update this digest when AIGP releases the template.
AIGP_TEMPLATE_SHA256 = "23f15f32057b41e0ec0a85020fe7f260dcb929d8f548ba8144e935ac230b6013"
# The resource types this repository's fragments add to the stage stack. agentic-harness's IAM catalog lists them as
# the stage service role's deploys_types (iam-catalog/aigp-iam.yaml), and its deploy coverage gate proves the role
# can create, read, update and delete each one; a new type here needs that AIGP change first.
FRAGMENT_RESOURCE_TYPES = {"AWS::IAM::Role", "AWS::Lambda::Function", "AWS::Lambda::Permission",
                           "AWS::BedrockAgentCore::GatewayTarget", "AWS::Logs::LogGroup"}
RAW = yaml.safe_load((KIT / "manifest.yaml").read_text(encoding="utf-8"))
# What agentic-harness probe_kit.py fills from the environment data and the live-state register (test values).
ACCOUNT = "111122223333"
REPOSITORY = f"{ACCOUNT}.dkr.ecr.us-west-2.amazonaws.com/{RAW['runtime_repository']}"
USE_CASE_KEY = f"arn:aws:kms:us-west-2:{ACCOUNT}:key/22222222-2222-2222-2222-222222222222"
# The edition switches the template declares: probe_kit.py takes them from the Control bundle's edition (demo values).
EDITION = {"NamedDataDeletionPolicy": "Delete", "DataDeletionPolicy": "Delete", "LogRetentionDays": "7"}


def resolved(raw=RAW):
    manifest = json.loads(json.dumps(raw))
    manifest.pop("runtime_repository")
    for stage in manifest["stages"]:
        stage["account_id"] = ACCOUNT
        stage["parameters"].update(
            RuntimeImageUri=f"{REPOSITORY}:dev-9", UseCaseKeyArn=USE_CASE_KEY,
            RuntimeRepositoryArn=f"arn:aws:ecr:us-west-2:{ACCOUNT}:repository/{raw['runtime_repository']}",
            # The GatewayRule inputs: the published hub catalog's fallback chain and drill, the register's priorities.
            ModelAlias=f"probe-{stage['name']}-primary.us.anthropic.claude-haiku-5-5",
            ModelRulePriority="1001", FallbackStatusCodes="429,5XX", FallbackErrors="CONNECTION_ERROR",
            FallbackFirstByteTimeoutMs="60000", FallbackCircuitBreaker="ENABLED",
            DrillModelAlias=f"probe-{stage['name']}-drill.us.anthropic.claude-haiku-5-5",
            DrillUnservableModel="anthropic.claude-aigp-x", DrillRulePriority="1002", DrillStatusCodes="400",
            DrillErrors="UNROUTABLE", DrillCircuitBreaker="DISABLED", DrillFirstByteTimeoutMs="60000",
            # The hub's policy: the bundle's retention_days and the hub catalog's Guardrail definition.
            MemoryExpiryDays="7", GuardrailPromptAttackStrength="HIGH", GuardrailContentFilterStrength="MEDIUM",
            **EDITION,
            # The hub catalog's primary route and its fallback (probe_kit.py with_hub_models).
            PrimaryModelId="us.example.primary-1", SecondaryModelId="us.example.fallback-1",
            # AIGP's tag policy: the environment and the stage name (probe_kit.py TAG_PARAMETERS).
            AigpEnvironment="np", AigpStage=stage["name"])
    return KitManifest.model_validate(manifest)


MANIFEST = resolved()
CONTROL = KitControlInputs.model_validate_json(
    (Path(__file__).with_name("fixtures") / "control-inputs.json").read_text(encoding="utf-8"))
TEMPLATES = [load_template((KIT / item).read_text(encoding="utf-8")) for item in MANIFEST.templates]
PROBE_IDS = {
    "VectorBucket", "VectorIndex", "KnowledgeBaseRole", "KnowledgeBase",
    "KnowledgeBaseSource", "Memory", "RuntimeRole", "Runtime", "Guardrail", "GuardrailVersion", "PrimaryModelTarget",
    "SecondaryModelTarget", "CloudFormationServiceRole", "ModelFallbackRule", "ModelFallbackDrillRule",
    # The e2e observability mandate: the Runtime's vended log and trace delivery.
    "RuntimeLogGroup", "RuntimeLogSource", "RuntimeTraceSource", "RuntimeLogDestination", "RuntimeTraceDestination",
    "RuntimeLogDelivery", "RuntimeTraceDelivery",
    "MemoryLogGroup", "MemoryLogSource", "MemoryLogDestination", "MemoryLogDelivery",  # T-obs-4
}
TOOL_IDS = {"SearchDocsRole", "SearchDocsLogGroup",
            "SearchDocsFunction", "SearchDocsGatewayInvoke", "SearchDocsTarget", "RuntimeTarget"}


class FakeChecks:
    """Access Analyzer stand-in: every check passes and is recorded."""

    def __init__(self) -> None:
        self.calls: list[str] = []

    def validate_policy(self, document, *, policy_type):
        self.calls.append("validate")
        return ()

    def check_access_not_granted(self, document, *, actions, policy_type):
        self.calls.append("access_not_granted")
        return AwsCustomPolicyCheckResult(check="check_access_not_granted", passed=True, reasons=())

    def check_no_public_access(self, document, *, resource_type):
        return AwsCustomPolicyCheckResult(check="check_no_public_access", passed=True, reasons=())

    def check_no_new_access(self, document, *, existing_document, policy_type):
        return AwsCustomPolicyCheckResult(check="check_no_new_access", passed=True, reasons=())


class FakeKms:
    def get_public_key(self, KeyId):  # noqa: N803 - the boto3 parameter name
        return {"KeyId": KeyId, "KeyUsage": "SIGN_VERIFY", "SigningAlgorithms": ["ECDSA_SHA_256"], "PublicKey": b"pk"}

    def sign(self, KeyId, Message, MessageType, SigningAlgorithm):  # noqa: N803
        return {"KeyId": KeyId, "SigningAlgorithm": SigningAlgorithm, "Signature": b"sig"}


def _signer():
    key = f"arn:aws:kms:us-west-2:{ACCOUNT}:key/11111111-1111-1111-1111-111111111111"
    return AwsKmsManifestSigner(key_arn=key, region_name="us-west-2", client=FakeKms())


def _kit(templates=TEMPLATES, checker=lambda _template: []):
    return generate_kit(MANIFEST, templates, profile=KitProfile(iam_analysis="report", key_mode=KeyMode.PER_USE_CASE),
                        control=CONTROL, checks=FakeChecks(), template_checker=checker, signer=_signer())


def test_the_kit_names_its_repository_only_never_an_account_tag_or_arn():
    assert RAW["runtime_repository"] == "aigp-np-onboarding-agent"
    for stage in RAW["stages"]:
        assert "account_id" not in stage
        assert not {"RuntimeImageUri", "RuntimeRepositoryArn", "UseCaseKeyArn"} & set(stage["parameters"])
        # The fallback chain is hub catalog data and the rule priorities live-state register values, never kit text.
        assert not {name for name in stage["parameters"] if name.startswith(("Fallback", "Drill"))}
        assert not {"ModelAlias", "ModelRulePriority"} & set(stage["parameters"])
        # One owner: the Control bundle and hub catalog set the Memory expiry and the Guardrail filter.
        assert not {"MemoryExpiryDays", "GuardrailPromptAttackStrength", "GuardrailContentFilterStrength"} & set(
            stage["parameters"])
        assert not {"AigpEnvironment", "AigpStage"} & set(stage["parameters"])  # AIGP's tag policy fills them
        assert not {"PrimaryModelId", "SecondaryModelId"} & set(stage["parameters"])  # the hub catalog's
        # The Control bundle's edition owns these (agentic-harness probe_kit.py refuses a kit that names one).
        assert not set(EDITION) & set(stage["parameters"])
    aigp = load_template((KIT / "aigp/use-case-dedicated-services.yaml").read_text(encoding="utf-8"))
    assert not {"Default"} & set(aigp["Parameters"]["MemoryExpiryDays"])
    assert not {"Default"} & set(aigp["Parameters"]["GuardrailPromptAttackStrength"])
    assert not {"Default"} & set(aigp["Parameters"]["GuardrailContentFilterStrength"])
    _condition, with_content, (prompt_attack,) = aigp["Resources"]["Guardrail"]["Properties"]["ContentPolicyConfig"][
        "FiltersConfig"]["Fn::If"]
    assert prompt_attack == with_content[0]
    assert prompt_attack["InputStrength"] == {"Ref": "GuardrailPromptAttackStrength"}
    assert all(item["InputStrength"] == {"Ref": "GuardrailContentFilterStrength"} for item in with_content[1:])
    # T10.2: the version the head pins must exist until the pin moves.
    version = aigp["Resources"]["GuardrailVersion"]
    assert version["DeletionPolicy"] == version["UpdateReplacePolicy"] == "Retain"


def test_the_kit_pins_the_docs_manifest_it_ships():
    # DR26: a docs change must change the kit digest, or the hook-up flow never runs Ingest for it.
    manifest = (Path(__file__).parents[1] / "data/manifest.json").read_bytes()
    assert RAW["docs_manifest"] == {"digest": "sha256:" + hashlib.sha256(manifest).hexdigest(),
                                    "documents": len(json.loads(manifest)["documents"])}
    assert MANIFEST.docs_manifest is not None and _kit().kit.docs_manifest == MANIFEST.docs_manifest


def test_the_kit_keeps_no_guard_rules_aigp_owns_them():
    # agentic-harness apps/console/infra/guard/ is the one owner: probe_kit.py checks the kit with it and the
    # hook-up flow refuses a kit checked with any other copy.
    assert not list(KIT.rglob("*.guard"))


def test_the_aigp_template_is_the_pinned_copy():
    digest = hashlib.sha256((KIT / "aigp/use-case-dedicated-services.yaml").read_bytes()).hexdigest()
    assert digest == AIGP_TEMPLATE_SHA256


def test_the_search_docs_tool_meets_the_e2e_observability_mandate():
    function = TEMPLATES[1]["Resources"]["SearchDocsFunction"]["Properties"]
    assert function["TracingConfig"] == {"Mode": "Active"}
    group = TEMPLATES[1]["Resources"][function["LoggingConfig"]["LogGroup"]["Ref"]]["Properties"]
    assert group["RetentionInDays"] == {"Ref": "LogRetentionDays"} and group["KmsKeyId"] == {"Ref": "UseCaseKeyArn"}
    # Its own name: Lambda auto-created /aws/lambda/<prefix>-search-docs in every stage, so CloudFormation
    # cannot create it.
    assert group["LogGroupName"] == {"Fn::Sub": "/aigp/use-case/${ResourcePrefix}/search-docs"}
    assert any("Deidentify" in item["Operation"] for item in group["DataProtectionPolicy"]["Statement"])


def test_the_memory_delivers_its_application_logs_to_a_log_group_on_the_use_case_key():
    resources = TEMPLATES[0]["Resources"]
    source = resources["MemoryLogSource"]["Properties"]
    assert source["LogType"] == "APPLICATION_LOGS" and source["ResourceArn"] == {"Fn::GetAtt": ["Memory", "MemoryArn"]}
    delivery = resources["MemoryLogDelivery"]["Properties"]
    assert delivery["DeliverySourceName"] == {"Ref": "MemoryLogSource"}
    destination = resources[delivery["DeliveryDestinationArn"]["Fn::GetAtt"][0]]["Properties"]
    group = resources[destination["DestinationResourceArn"]["Fn::GetAtt"][0]]["Properties"]
    assert group["KmsKeyId"] == {"Ref": "UseCaseKeyArn"} and group["RetentionInDays"] == {"Ref": "LogRetentionDays"}
    # Under the prefix the use-case key policy already grants CloudWatch Logs: no key change, no new key.
    assert group["LogGroupName"] == {"Fn::Sub": "/aigp/use-case/${ResourcePrefix}/memory"}


def test_the_fragments_add_only_the_resource_types_aigp_covers_for_the_stage_role():
    templates = yaml.safe_load((KIT / "manifest.yaml").read_text())["templates"]
    names = [name for name in templates if not name.startswith("aigp/")]
    types = {body["Type"] for name in names
             for body in load_template((KIT / name).read_text(encoding="utf-8"))["Resources"].values()}
    assert types <= FRAGMENT_RESOURCE_TYPES, sorted(types - FRAGMENT_RESOURCE_TYPES)


def test_kit_updates_the_probe_stack_in_place_and_adds_only_the_tool_and_runtime_target():
    kit = _kit()
    template = json.loads(kit.files["template.json"])
    assert MANIFEST.stack_name == "aigp-np-probe-dev" and set(template["Resources"]) == PROBE_IDS | TOOL_IDS
    target = template["Resources"]["SearchDocsTarget"]["Properties"]
    assert target["Name"] == {"Fn::Sub": "${ResourcePrefix}-search-docs"}  # tool probe-search-docs___search_docs
    assert target["TargetConfiguration"]["Mcp"]["Lambda"]["ToolSchema"]["InlinePayload"][0]["Name"] == "search_docs"
    assert kit.signature["kit_digest"] == kit.kit.digest and kit.kit.agent_ref == "agent:onboarding-agent"


def test_the_runtime_target_calls_the_probe_runtime_with_the_gateways_own_token():
    template = json.loads(_kit().files["template.json"])
    target = template["Resources"]["RuntimeTarget"]["Properties"]
    # Try the agent (BLD-3) reads this name from AIGP_TRY_AGENT_TARGETS; the route regex allows it.
    assert target["Name"] == {"Fn::Sub": "${ResourcePrefix}-runtime"}
    assert target["GatewayIdentifier"] == {"Ref": "GatewayIdentifier"}
    # np 2026-11-12: JWT_PASSTHROUGH carries no workload identity chain, so the Gateway-only Runtime answered 401.
    assert target["CredentialProviderConfigurations"] == [{"CredentialProviderType": "OAUTH", "CredentialProvider": {
        "OauthCredentialProvider": {"ProviderArn": {"Ref": "GatewayRuntimeCredentialProviderArn"},
                                    "GrantType": "CLIENT_CREDENTIALS", "Scopes": [{"Ref": "RuntimeAllowedScope"}]}}}]
    jwt = template["Resources"]["Runtime"]["Properties"]["AuthorizerConfiguration"]["CustomJWTAuthorizer"]
    assert jwt["AllowedScopes"] == [{"Ref": "RuntimeAllowedScope"}] and "AllowedWorkloadConfiguration" in jwt
    # Each value from its owner, the AIGP identity stack (SSM), never a copy.
    for stage in MANIFEST.stages:
        assert stage.parameters["RuntimeAllowedClientId"] == "/aigp/np/aigp-np-identity/GatewayRuntimeClientId"
        assert stage.parameters["RuntimeAllowedScope"] == "/aigp/np/aigp-np-identity/GatewayRuntimeScope"
        assert stage.parameters["GatewayRuntimeCredentialProviderArn"] == \
            "/aigp/np/aigp-np-identity/GatewayRuntimeCredentialProviderArn"
    runtime = target["TargetConfiguration"]["Http"]["AgentcoreRuntime"]
    assert set(target["TargetConfiguration"]) == {"Http"} and set(runtime) == {"Arn", "Schema"}
    assert runtime["Arn"] == {"Fn::GetAtt": ["Runtime", "AgentRuntimeArn"]}
    # SSM name that host.py publishes for the foundation stack (/aigp/np/<stack>/<OutputKey>).
    assert MANIFEST.stages[0].parameters["GatewayIdentifier"] == "/aigp/np/aigp-np-gw-foundation/GatewayId"


def test_every_runtime_gateway_target_has_an_openapi_schema_for_the_invocations_the_agent_reads():
    """An HTTP-protocol Runtime target needs a schema (gateway-target-http-runtime.html): without one the policy
    engine refuses the Runtime-route permit ("The gateway has a dynamic target", np 2026-11-14)."""
    templates = [load_template((KIT / name).read_text(encoding="utf-8")) for name in RAW["templates"]]
    runtimes = [body["Properties"]["TargetConfiguration"]["Http"]["AgentcoreRuntime"]
                for template in templates for body in template["Resources"].values()
                if body["Type"] == "AWS::BedrockAgentCore::GatewayTarget"
                and "AgentcoreRuntime" in (body["Properties"].get("TargetConfiguration") or {}).get("Http", {})]
    assert runtimes
    for runtime in runtimes:
        document = json.loads(runtime["Schema"]["Source"]["InlinePayload"])
        assert document["openapi"].startswith("3.0.") and set(document["paths"]) == {"/invocations"}
        post = document["paths"]["/invocations"]
        assert set(post) == {"post"} and post["post"]["operationId"]
        body = post["post"]["requestBody"]["content"]["application/json"]["schema"]
        # The fields app.handle() reads from the payload, and only those.
        assert body["type"] == "object" and body["required"] == ["prompt"]
        assert set(body["properties"]) == {"prompt", "fault"}
        assert "application/json" in post["post"]["responses"]["200"]["content"]


def test_the_kit_owns_the_runtime_name_one_per_stage_prefix():
    """agentic-harness reads the Runtime role and Gateway target name from these templates (np.toml kit: sources)."""
    target = load_template((KIT / "runtime-target.yaml").read_text(encoding="utf-8"))
    base = load_template((KIT / "aigp/use-case-dedicated-services.yaml").read_text(encoding="utf-8"))
    name = {"Fn::Sub": "${ResourcePrefix}-runtime"}
    assert target["Resources"]["RuntimeTarget"]["Properties"]["Name"] == name
    assert target["Outputs"]["RuntimeTargetName"]["Value"] == name
    assert base["Resources"]["RuntimeRole"]["Properties"]["RoleName"] == name
    assert all(stage["parameters"]["ResourcePrefix"] for stage in RAW["stages"])


def test_the_tool_role_is_bounded_and_read_only_and_no_role_calls_models():
    policies = {item["name"]: item["document"] for item in json.loads(_kit().files["policies.json"])}
    tool = policies["SearchDocsRole/search-docs"]["Statement"]
    assert {item["Sid"] for item in tool} == {"RetrieveOnly", "Logs", "Traces"}
    assert tool[0]["Action"] == "bedrock:Retrieve"
    role = TEMPLATES[1]["Resources"]["SearchDocsRole"]["Properties"]
    source = role["Policies"][0]["PolicyDocument"]["Statement"][0]["Resource"]
    assert source == {"Fn::GetAtt": ["KnowledgeBase", "KnowledgeBaseArn"]}  # this one KB, never "*"
    assert role["PermissionsBoundary"] == {"Ref": "PermissionsBoundaryArn"}
    for name in ("RuntimeRole/runtime", "SearchDocsRole/search-docs"):
        actions = json.dumps([item["Action"] for item in policies[name]["Statement"]])
        assert "InvokeModel" not in actions and "Converse" not in actions


def test_a_fragment_granting_a_direct_model_call_is_refused():
    fragment = json.loads(json.dumps(TEMPLATES[1]))
    fragment["Resources"]["SearchDocsRole"]["Properties"]["Policies"][0]["PolicyDocument"]["Statement"][0][
        "Action"] = ["bedrock:Retrieve", "bedrock:InvokeModel"]
    with pytest.raises(KitRefused, match="model_route"):
        _kit([TEMPLATES[0], fragment, *TEMPLATES[2:]])


def test_the_lambda_only_retrieves_and_validates_its_input(monkeypatch, capsys):
    calls = []

    class Client:
        def retrieve(self, **kwargs):
            calls.append(kwargs)
            return {"retrievalResults": [
                {"location": {"s3Location": {"uri": f"s3://b/docs/{doc}.md"}}, "content": {"text": text}}
                for doc, text in (("installation", "Use Python 3.12."), ("adoption", "Adopt."),
                                  ("installation", "Run uv sync."), ("readme", "Start here."))]}

    import boto3

    monkeypatch.setattr(boto3, "client", lambda name, **_: Client() if name == "bedrock-agent-runtime" else None)
    monkeypatch.setenv("KNOWLEDGE_BASE_ID", "KB1")
    namespace: dict = {}
    exec(TEMPLATES[1]["Resources"]["SearchDocsFunction"]["Properties"]["Code"]["ZipFile"], namespace)
    aigp = {"user": "sub-1", "client": "c-1", "session": "s-1", "trace": "t-1"}
    assert namespace["handler"]({"query": "python?", "top_k": 2, "_aigp": aigp}, None) == {
        "results": [{"doc_id": "installation", "text": "Use Python 3.12.\n\n...\n\nRun uv sync."},
                    {"doc_id": "adoption", "text": "Adopt."}]}  # top_k documents by best chunk, chunks grouped
    # The e2e mandate's join line: the _aigp keys, session.id and trace_id, the result count; no user, no query text.
    line = json.loads(capsys.readouterr().out.strip().splitlines()[-1])
    assert line == {"event": "aigp.tool.search_docs", "aigp_keys": ["client", "session", "trace", "user"],
                    "session.id": "s-1", "trace_id": "t-1", "results": 2}
    assert calls[0]["knowledgeBaseId"] == "KB1"
    assert calls[0]["retrievalConfiguration"]["vectorSearchConfiguration"]["numberOfResults"] == 50  # chunk pool
    for bad in ({"query": ""}, {"query": "q", "top_k": 50}):
        with pytest.raises(ValueError):
            namespace["handler"](bad, None)


# AIGP's guard file in an agentic-harness checkout beside this one (a reference, never a copy).
AIGP_GUARD = (Path(__file__).resolve().parents[2]
              / "agentic-harness/apps/console/infra/guard/use-case-dedicated-services.guard")


@pytest.mark.skipif(not (shutil.which("cfn-lint") and shutil.which("cfn-guard") and AIGP_GUARD.is_file()),
                    reason="cfn tools or the agentic-harness checkout beside this repository are missing")
def test_cfn_lint_and_aigps_guard_pass_on_the_composed_template():
    checker = CfnLintGuardChecker((AIGP_GUARD,))
    assert _kit(checker=checker).kit.kit_id == "onboarding-agent-dev-1"


def test_the_source_bucket_is_retained_build_owned_and_outside_the_np_stack():
    template = load_template((KIT / "source-bucket.yaml").read_text(encoding="utf-8"))
    assert "source-bucket.yaml" not in MANIFEST.templates
    # owner rule: one customer-managed key per use case, so this stack creates none
    assert not [body for body in template["Resources"].values() if body["Type"] == "AWS::KMS::Key"]
    for name in ("SourceBucket",):
        body = template["Resources"][name]
        tags = {item["Key"]: item["Value"] for item in body["Properties"]["Tags"]}
        assert body["DeletionPolicy"] == body["UpdateReplacePolicy"] == "Retain"
        assert tags["aigp:owner"] == "build" and "aigp:environment" not in tags
    bucket = template["Resources"]["SourceBucket"]["Properties"]
    assert bucket["VersioningConfiguration"] == {"Status": "Enabled"}
    rule = bucket["BucketEncryption"]["ServerSideEncryptionConfiguration"][0]["ServerSideEncryptionByDefault"]
    assert rule == {"SSEAlgorithm": "aws:kms"}  # the AWS managed aws/s3 key: no extra customer key
    # host.py fills AigpEnvironmentName when it plans the template (tests/test_kit_environment.py: np as before).
    parameters = {body["Properties"]["Name"]["Fn::Sub"].replace("${AigpEnvironmentName}", "np")
                  for body in template["Resources"].values() if body["Type"] == "AWS::SSM::Parameter"}
    stage = MANIFEST.stages[0].parameters
    assert parameters == {stage["SourceBucketName"], stage["SourceBucketKeyArn"]}


def test_one_kit_promotes_dev_test_prod_on_one_image_with_a_resource_prefix_per_stage():
    # EXE-4 (plan v23): the hub's CD stages, in order. The pin is the user's (tools/pin_hub.py): one hub head, its
    # number the approved version.
    assert [stage["name"] for stage in RAW["stages"]] == ["dev", "test", "prod"]
    scope, _, version = RAW["control_bundle_ref"].partition("@")
    assert re.fullmatch(r"hub:[a-z][a-z0-9]{1,7}", scope) and version == str(RAW["approved_bundle_version"])
    prefixes = [stage["parameters"]["ResourcePrefix"] for stage in RAW["stages"]]
    assert prefixes == ["probe", "probetest", "probeprod"]  # each stage service role acts only on its own names
    for stage in RAW["stages"]:
        assert {k: v for k, v in stage["parameters"].items() if k != "ResourcePrefix"} == {
            k: v for k, v in RAW["stages"][0]["parameters"].items() if k != "ResourcePrefix"}
    kit = _kit()
    assert kit.kit.stages == ("dev", "test", "prod")
    images = {json.dumps(json.loads(kit.files[f"parameters/{stage}.json"])).count(f"{REPOSITORY}:dev-9")
              for stage in kit.kit.stages}
    assert images == {1}


def test_one_key_per_use_case_the_kit_creates_none_and_every_stage_uses_the_same_one():
    """Owner rule (prod option A): the use case's one key comes from AIGP's use-case key stack (rotation on)."""
    for template in TEMPLATES:
        assert not [name for name, body in template["Resources"].items() if body["Type"] == "AWS::KMS::Key"]
    kit = _kit()
    keys = {item["ParameterValue"] for stage in kit.kit.stages
            for item in json.loads(kit.files[f"parameters/{stage}.json"]) if item["ParameterKey"] == "UseCaseKeyArn"}
    assert keys == {USE_CASE_KEY}


# CloudFormation intrinsic functions: a one-key mapping the schema walk below does not descend into.
INTRINSICS = {"Ref", "Condition"} | {f"Fn::{name}" for name in (
    "Base64", "Cidr", "FindInMap", "GetAtt", "GetAZs", "If", "ImportValue", "Join", "Length", "Select", "Split", "Sub",
    "ToJsonString", "Transform", "And", "Equals", "Not", "Or")}


def _extraneous(value, schema, definitions, path):
    """Keys of literal mappings that a resource schema's ``additionalProperties: false`` does not allow."""
    if "$ref" in schema:
        schema = definitions[schema["$ref"].rsplit("/", 1)[-1]]
    branches = schema.get("oneOf") or schema.get("anyOf")
    if branches:  # the branch the mapping selects (its required keys present), else the closest
        keys = set(value) if isinstance(value, dict) else set()
        chosen = [branch for branch in branches if set(branch.get("required") or ()) <= keys] or branches
        found = [_extraneous(value, {**schema, **branch, "oneOf": None, "anyOf": None}, definitions, path)
                 for branch in chosen]
        return min(found, key=len)
    if isinstance(value, list) and isinstance(schema.get("items"), dict):
        return [key for index, item in enumerate(value)
                for key in _extraneous(item, schema["items"], definitions, f"{path}[{index}]")]
    if not isinstance(value, dict) or (len(value) == 1 and next(iter(value)) in INTRINSICS):
        return []
    found, named, patterns = [], schema.get("properties") or {}, schema.get("patternProperties") or {}
    for key, item in value.items():
        sub = named.get(key) or next((body for pattern, body in patterns.items() if re.search(pattern, key)), None)
        if sub is not None:
            found += _extraneous(item, sub, definitions, f"{path}.{key}")
        elif schema.get("additionalProperties") is False:
            found.append(f"{path}.{key}")
    return found


def test_every_kit_template_validates_against_cfn_lints_bundled_cloudformation_schemas():
    # A property AWS rejects fails here, not in the live deploy: cfn-lint's bundled provider schemas (the
    # CloudFormation resource schemas) for every resource of the composed kit, plus cfn-lint itself. The schema walk
    # catches what cfn-lint's E3002 misses inside nested schemas (14 Nov 2026: `AdditionalProperties` on a Gateway
    # target ToolSchema InputSchema property, "extraneous key [AdditionalProperties] is not permitted").
    from cfnlint.api import ManualArgs, lint
    from cfnlint.schema import PROVIDER_SCHEMA_MANAGER

    composed = _kit().files["template.json"]
    composed = composed.decode() if isinstance(composed, bytes) else composed
    errors = [str(match) for match in lint(composed, config=ManualArgs(regions=["us-west-2"]))
              if match.rule.severity == "error"]
    assert not errors, errors
    extraneous = []
    for logical, body in json.loads(composed)["Resources"].items():
        schema = PROVIDER_SCHEMA_MANAGER.get_resource_schema("us-west-2", body["Type"]).schema
        extraneous += _extraneous(body.get("Properties") or {}, schema, schema.get("definitions") or {}, logical)
    assert not extraneous, extraneous
