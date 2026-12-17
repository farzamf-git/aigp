"""BLD-1: the hook-up kit generator, its IAM analysis disposition, signing and the MCP server kit type."""

from __future__ import annotations

import hashlib
import json
from dataclasses import dataclass

import pytest
from pydantic import ValidationError

from agentic_harness_delivery.cd.integrations.aws.kms_signing import AwsKmsManifestSigner
from agentic_harness_delivery.deployment.hookup_kit import (
    CfnLintGuardChecker,
    KeyMode,
    KitControlInputs,
    KitIamCheck,
    KitManifest,
    KitProfile,
    KitRefused,
    generate_kit,
    load_template,
    write_kit,
)
from agentic_harness_delivery.iam.contracts import (
    AwsCustomPolicyCheckResult,
    AwsPolicyValidationFinding,
)
from agentic_harness_testing.aws_shapes import shaped

DIGEST = "sha256:" + "1" * 64
PACKAGE_KEY = "arn:aws:kms:us-west-2:111111111111:key/11111111-1111-1111-1111-111111111111"
BUNDLE_KEY = "arn:aws:kms:us-west-2:111111111111:key/22222222-2222-2222-2222-222222222222"
BOUNDARY = "arn:aws:iam::111111111111:policy/aigp-np-boundary"
DENIED = ("iam:CreateUser", "kms:ScheduleKeyDeletion")

TEMPLATE = """
AWSTemplateFormatVersion: "2010-09-09"
Parameters:
  PermissionsBoundaryArn: {Type: String}
  KeyMode: {Type: String, AllowedValues: [per_use_case, per_purpose]}
  Name: {Type: String}
Conditions:
  PerPurpose: !Equals [!Ref KeyMode, per_purpose]
Resources:
  UseCaseKey:
    Type: AWS::KMS::Key
    DeletionPolicy: Retain
    UpdateReplacePolicy: Retain
    Properties:
      EnableKeyRotation: !If [PerPurpose, true, false]
      KeyPolicy:
        Version: "2012-10-17"
        Statement:
          - {Sid: Root, Effect: Allow, Principal: {AWS: !Sub "arn:${AWS::Partition}:iam::${AWS::AccountId}:root"}, Action: "kms:*", Resource: "*"}
          - {Sid: Runtime, Effect: Allow, Principal: {AWS: !GetAtt RuntimeRole.Arn}, Action: [kms:Decrypt], Resource: "*"}
  RuntimeRole:
    Type: AWS::IAM::Role
    Properties:
      RoleName: !Sub "${Name}-runtime"
      PermissionsBoundary: !Ref PermissionsBoundaryArn
      AssumeRolePolicyDocument:
        Version: "2012-10-17"
        Statement: [{Effect: Allow, Principal: {Service: bedrock-agentcore.amazonaws.com}, Action: sts:AssumeRole}]
      Policies:
        - PolicyName: runtime
          PolicyDocument:
            Version: "2012-10-17"
            Statement: [{Effect: Allow, Action: [kms:Decrypt], Resource: !GetAtt UseCaseKey.Arn}]
"""


def _manifest(**change) -> KitManifest:
    fields = {
        "kit_id": "kit-probe-1",
        "kind": "use_case",
        "use_case_ref": "use-case:probe",
        "agent_ref": "agent:probe",
        "package_ref": "package:probe@1",
        "package_digest": DIGEST,
        "control_bundle_ref": "spoke-a@3",
        "approved_bundle_version": 3,
        "control_bundle_digest": DIGEST,
        "release_seq": 1,
        "stack_name": "aigp-np-probe-dev",
        "templates": ("base.yaml",),
        "stages": (
            {"name": "dev", "account_id": "111111111111", "region": "us-west-2", "parameters": {"Name": "probe-dev"}},
            {"name": "test", "account_id": "111111111111", "region": "us-west-2", "parameters": {"Name": "probe-test"}},
        ),
    }
    return KitManifest.model_validate({**fields, **change})


CONTROL = KitControlInputs(permissions_boundary_arn=BOUNDARY, denied_actions=DENIED, bundle_signing_key_refs=(BUNDLE_KEY,))


@dataclass
class FakeChecks:
    """Fake Access Analyzer: records calls, fails the named policies per check."""

    validate_errors: tuple[str, ...] = ()
    granted: tuple[str, ...] = ()
    public: tuple[str, ...] = ()
    new_access: tuple[str, ...] = ()

    def __post_init__(self) -> None:
        self.calls: list[str] = []

    @staticmethod
    def _result(check: str, failed: bool) -> AwsCustomPolicyCheckResult:
        return AwsCustomPolicyCheckResult(check=check, passed=not failed, reasons=("granted",) if failed else ())

    def validate_policy(self, document, *, policy_type):
        """Return an INVALID_ACTION finding for each configured marker in the document."""
        self.calls.append(f"validate:{policy_type.value}")
        text = json.dumps(document)
        return tuple(
            AwsPolicyValidationFinding(finding_type="ERROR", issue_code="INVALID_ACTION")
            for marker in self.validate_errors
            if marker in text
        )

    def check_access_not_granted(self, document, *, actions, policy_type):
        """Fail when the document grants a configured action."""
        self.calls.append("access_not_granted")
        assert actions  # the hub list from the bundle, never empty
        return self._result("check_access_not_granted", any(action in json.dumps(document) for action in self.granted))

    def check_no_public_access(self, document, *, resource_type):
        """Fail when the document contains a configured public marker."""
        self.calls.append(f"public:{resource_type}")
        return self._result("check_no_public_access", any(marker in json.dumps(document) for marker in self.public))

    def check_no_new_access(self, document, *, existing_document, policy_type):
        """Fail when the document contains a configured new-access marker."""
        self.calls.append("no_new_access")
        return self._result("check_no_new_access", any(marker in json.dumps(document) for marker in self.new_access))


@shaped("kms")
class FakeKms:
    """Fake KMS client behind the real ``AwsKmsManifestSigner``."""

    def __init__(self) -> None:
        self.signed: list[bytes] = []

    def get_public_key(self, KeyId):
        return {"KeyId": KeyId, "KeyUsage": "SIGN_VERIFY", "SigningAlgorithms": ["ECDSA_SHA_256"], "PublicKey": b"pk"}

    def sign(self, KeyId, Message, MessageType, SigningAlgorithm):
        self.signed.append(Message)
        return {"KeyId": KeyId, "SigningAlgorithm": SigningAlgorithm, "Signature": b"sig:" + Message[:4]}


def _signer(key: str = PACKAGE_KEY) -> AwsKmsManifestSigner:
    return AwsKmsManifestSigner(key_arn=key, region_name="us-west-2", client=FakeKms())


def _generate(template: str = TEMPLATE, *, manifest=None, iam_analysis="report", key_mode=KeyMode.PER_USE_CASE,
              checks=None, lint=(), signer=None, baseline=None, control=CONTROL):
    return generate_kit(
        manifest or _manifest(),
        [load_template(template)],
        profile=KitProfile(iam_analysis=iam_analysis, key_mode=key_mode),
        control=control,
        checks=checks or FakeChecks(),
        template_checker=lambda _template: list(lint),
        signer=signer or _signer(),
        baseline=baseline,
    )


def _with_policy_action(action: str) -> str:
    return TEMPLATE.replace("Statement: [{Effect: Allow, Action: [kms:Decrypt], Resource: !GetAtt UseCaseKey.Arn}]",
                            f"Statement: [{{Effect: Allow, Action: [kms:Decrypt, {action!r}], Resource: '*'}}]")


def test_kit_digest_and_files_are_stable_and_every_file_is_an_artifact():
    first, second = _generate(), _generate()
    assert first.kit.digest == second.kit.digest
    assert first.files == second.files
    assert {item.name for item in first.kit.artifacts} == set(first.files)
    assert first.kit.signing_key_ref == PACKAGE_KEY
    assert first.signature["kit_digest"] == first.kit.digest
    assert set(first.files) >= {"template.json", "policies.json", "analysis.json", "parameters/dev.json", "parameters/test.json"}


def test_parameters_are_fully_resolved_and_carry_the_platform_values():
    kit = _generate(key_mode=KeyMode.PER_PURPOSE)
    dev = {item["ParameterKey"]: item["ParameterValue"] for item in json.loads(kit.files["parameters/dev.json"])}
    assert dev == {"KeyMode": "per_purpose", "Name": "probe-dev", "PermissionsBoundaryArn": BOUNDARY}


@pytest.mark.parametrize(("parameters", "reason"), [
    ({}, "parameter Name has no value"),
    ({"Name": "${Name}"}, "placeholder"),
    ({"Name": "<name>"}, "placeholder"),
    ({"Name": "probe", "Other": "x"}, "unknown parameter Other"),
    ({"Name": "probe", "KeyMode": "per_purpose"}, "KeyMode is set by the platform"),
    ({"Name": "probe", "PermissionsBoundaryArn": "arn:aws:iam::111111111111:policy/other"}, "PermissionsBoundaryArn is set by the platform"),
])
def test_unresolved_or_overridden_parameters_fail_closed(parameters, reason):
    manifest = _manifest(stages=({"name": "dev", "account_id": "111111111111", "region": "us-west-2", "parameters": parameters},))
    with pytest.raises(KitRefused, match=reason):
        _generate(manifest=manifest)


def test_any_lint_or_guard_finding_fails_closed():
    with pytest.raises(KitRefused, match="lint or guard: E3001"):
        _generate(lint=["E3001 bad property"])


def test_template_size_limit_fails_closed():
    big = TEMPLATE + "Outputs:\n" + "".join(f"  O{i}: {{Value: {'x' * 1000}}}\n" for i in range(1100))
    with pytest.raises(KitRefused, match="1048576-byte"):
        _generate(big)


def test_a_logical_id_defined_twice_is_refused():
    with pytest.raises(KitRefused, match="Resources.UseCaseKey is defined twice"):
        generate_kit(_manifest(), [load_template(TEMPLATE), load_template(TEMPLATE)],
                     profile=KitProfile(iam_analysis="report", key_mode=KeyMode.PER_USE_CASE), control=CONTROL,
                     checks=FakeChecks(), template_checker=lambda _t: [], signer=_signer())


@pytest.mark.parametrize("action", ["bedrock:InvokeModel", "bedrock:InvokeModel*", "bedrock:Converse*", "bedrock:*", "*"])
def test_a_model_call_path_outside_the_gateway_fails(action):
    with pytest.raises(KitRefused, match="models are called through the Gateway only"):
        _generate(_with_policy_action(action))


@pytest.mark.parametrize("iam_analysis", ["report", "block"])
@pytest.mark.parametrize(("case", "match"), [
    ("boundary", "permissions_boundary: RuntimeRole MISSING_BOUNDARY"),
    ("validate", "validate_policy: RuntimeRole/runtime INVALID_ACTION"),
    ("denied", "check_access_not_granted: RuntimeRole/runtime granted"),
])
def test_boundary_validation_errors_and_denied_actions_block_in_both_profiles(iam_analysis, case, match):
    template, checks = TEMPLATE, FakeChecks()
    if case == "boundary":
        template = TEMPLATE.replace("      PermissionsBoundary: !Ref PermissionsBoundaryArn\n", "")
    elif case == "validate":
        template, checks = _with_policy_action("s3:GetObjekt"), FakeChecks(validate_errors=("s3:GetObjekt",))
    else:
        template, checks = _with_policy_action("iam:CreateUser"), FakeChecks(granted=("iam:CreateUser",))
    with pytest.raises(KitRefused, match=match) as refused:
        _generate(template, iam_analysis=iam_analysis, checks=checks)
    assert refused.value.analysis is not None  # the report is kept for the conformance evidence


def test_an_advisory_finding_is_reported_with_report_and_fails_closed_with_block():
    checks = FakeChecks(public=("bedrock-agentcore",))
    kit = _generate(iam_analysis="report", checks=checks)
    assert [(item.check, item.resource_ref) for item in kit.analysis.findings] == [(KitIamCheck.EXTERNAL_ACCESS, "RuntimeRole")]
    assert kit.signature["signature"]  # still signed in demo
    with pytest.raises(KitRefused, match="external_access: RuntimeRole"):
        _generate(iam_analysis="block", checks=checks)


def test_validate_policy_warnings_never_block():
    class Warnings(FakeChecks):
        def validate_policy(self, document, *, policy_type):
            return (AwsPolicyValidationFinding(finding_type="SECURITY_WARNING", issue_code="PASS_ROLE_WITH_STAR"),)

    kit = _generate(iam_analysis="block", checks=Warnings())
    assert {item.finding_type for item in kit.analysis.findings} == {"SECURITY_WARNING"}


def test_no_new_access_runs_against_the_approved_baseline_only_when_given():
    assert KitIamCheck.NO_NEW_ACCESS not in _generate().analysis.checks_run
    checks = FakeChecks(new_access=("kms:Decrypt",))
    kit = _generate(checks=checks, baseline={"RuntimeRole/runtime": {"Version": "2012-10-17", "Statement": []}})
    assert KitIamCheck.NO_NEW_ACCESS in kit.analysis.checks_run
    assert "no_new_access" in checks.calls
    with pytest.raises(KitRefused, match="check_no_new_access"):
        _generate(checks=checks, iam_analysis="block", baseline={})


def test_policies_are_resolved_for_analysis_with_role_arns_and_conservative_wildcards():
    kit = _generate()
    policies = {item["name"]: item for item in json.loads(kit.files["policies.json"])}
    assert set(policies) == {"RuntimeRole", "RuntimeRole/runtime", "UseCaseKey"}
    key_statements = policies["UseCaseKey"]["document"]["Statement"]
    assert key_statements[0]["Principal"]["AWS"] == "arn:aws:iam::111111111111:root"
    assert key_statements[1]["Principal"]["AWS"] == "arn:aws:iam::111111111111:role/probe-dev-runtime"
    assert policies["RuntimeRole/runtime"]["document"]["Statement"][0]["Resource"] == "*"


@pytest.mark.finding("T5")
def test_a_kit_signed_with_a_control_bundle_key_is_refused():
    with pytest.raises(KitRefused, match="never a Control bundle key"):
        _generate(signer=_signer(BUNDLE_KEY))


@pytest.mark.finding("CB4")
def test_the_kit_pins_build_inputs_only():
    with pytest.raises(ValidationError):
        _manifest(gateway_client_id="abc")  # live platform facts come from the receipt, never the kit
    with pytest.raises(ValidationError):
        _manifest(denied_actions=["iam:CreateUser"])  # Control values come from the bundle, never the Builder
    with pytest.raises(ValidationError):
        _manifest(package_ref=None)  # the candidate's artifact ref and digest are required (gap 6)


def test_mcp_server_kit_type_endpoint_and_runtime_hosting():
    endpoint = {"server_id": "probe-mcp", "level": "spoke", "hosting": "endpoint", "endpoint": "https://mcp.example.com/mcp"}
    kit = _generate(manifest=_manifest(kind="mcp_server", mcp_server=endpoint))
    assert json.loads(kit.files["kit-manifest.json"])["manifest"]["mcp_server"]["hosting"] == "endpoint"
    runtime = {"server_id": "probe-mcp", "level": "hub", "hosting": "agentcore_runtime"}
    with pytest.raises(KitRefused, match="exactly one AgentCore Runtime"):
        _generate(manifest=_manifest(kind="mcp_server", mcp_server=runtime))
    with pytest.raises(ValidationError):
        _manifest(kind="mcp_server")
    with pytest.raises(ValidationError):
        _manifest(kind="mcp_server", mcp_server={**endpoint, "endpoint": None})
    with pytest.raises(ValidationError):
        _manifest(mcp_server=endpoint)


def test_an_endpoint_hosted_mcp_server_kit_deploys_no_runtime():
    template = TEMPLATE + """  Runtime:
    Type: AWS::BedrockAgentCore::Runtime
    Properties:
      AgentRuntimeName: probe
      RoleArn: !GetAtt RuntimeRole.Arn
      AgentRuntimeArtifact: {ContainerConfiguration: {ContainerUri: 111111111111.dkr.ecr.us-west-2.amazonaws.com/probe:1}}
"""
    endpoint = {"server_id": "probe-mcp", "level": "spoke", "hosting": "endpoint", "endpoint": "https://mcp.example.com/mcp"}
    with pytest.raises(KitRefused, match="deploys no AgentCore Runtime"):
        _generate(template, manifest=_manifest(kind="mcp_server", mcp_server=endpoint))
    runtime = {"server_id": "probe-mcp", "level": "hub", "hosting": "agentcore_runtime"}
    assert _generate(template, manifest=_manifest(kind="mcp_server", mcp_server=runtime)).kit


def test_write_kit_writes_every_artifact_once(tmp_path):
    kit = _generate()
    write_kit(kit, tmp_path / "kit")
    written = {str(path.relative_to(tmp_path / "kit")) for path in (tmp_path / "kit").rglob("*.json")}
    assert written == set(kit.files) | {"kit.json", "kit.sig.json", "kit.envelope.json"}
    with pytest.raises(KitRefused, match="not empty"):
        write_kit(kit, tmp_path / "kit")


def test_the_control_inputs_cannot_be_emptied():
    with pytest.raises(ValidationError):
        KitControlInputs(permissions_boundary_arn=BOUNDARY, denied_actions=(), bundle_signing_key_refs=(BUNDLE_KEY,))
    with pytest.raises(ValidationError):
        KitControlInputs.model_validate({**CONTROL.model_dump(), "bundle_signing_key_refs": ()})


def test_unknown_profile_values_fail_closed():
    with pytest.raises(ValidationError):
        KitProfile(iam_analysis="off", key_mode=KeyMode.PER_USE_CASE)
    with pytest.raises(ValidationError):
        KitProfile(iam_analysis="report", key_mode="per_stage")
    report = _generate(checks=FakeChecks(public=("bedrock-agentcore",))).analysis
    assert report.blocking("off")  # an unknown disposition blocks advisory findings too


def test_a_role_kit_without_the_boundary_parameter_is_refused():
    template = TEMPLATE.replace("  PermissionsBoundaryArn: {Type: String}\n", "")
    with pytest.raises(KitRefused, match="declares the PermissionsBoundaryArn parameter"):
        _generate(template)


def test_cli_refuses_and_exits_1_before_any_aws_call(tmp_path, capsys, monkeypatch):
    from agentic_harness_delivery.deployment import hookup_kit

    monkeypatch.setenv("AWS_ACCESS_KEY_ID", "test")
    monkeypatch.setenv("AWS_SECRET_ACCESS_KEY", "test")
    (tmp_path / "base.yaml").write_text(TEMPLATE, encoding="utf-8")
    (tmp_path / "manifest.json").write_text(_manifest().model_dump_json(), encoding="utf-8")
    (tmp_path / "control.json").write_text(CONTROL.model_dump_json(), encoding="utf-8")
    (tmp_path / "x.guard").write_text("", encoding="utf-8")
    code = hookup_kit.main([
        "--manifest", str(tmp_path / "manifest.json"), "--control-inputs", str(tmp_path / "control.json"),
        "--iam-analysis", "report", "--key-mode", "per_use_case", "--signing-key-arn", BUNDLE_KEY,
        "--region", "us-west-2", "--guard", str(tmp_path / "x.guard"), "--out", str(tmp_path / "kit"),
    ])
    assert code == 1
    assert "never a Control bundle key" in capsys.readouterr().err
    assert not (tmp_path / "kit").exists()


def test_an_allow_with_not_action_cannot_bypass_the_model_route():
    template = TEMPLATE.replace(
        "Statement: [{Effect: Allow, Action: [kms:Decrypt], Resource: !GetAtt UseCaseKey.Arn}]",
        "Statement: [{Effect: Allow, NotAction: [iam:*], Resource: '*'}]")
    with pytest.raises(KitRefused, match="grants bedrock:InvokeModel"):
        _generate(template)


KB_ROLE = """  KnowledgeBaseRole:
    Type: AWS::IAM::Role
    Properties:
      PermissionsBoundary: !Ref PermissionsBoundaryArn
      AssumeRolePolicyDocument:
        Version: "2012-10-17"
        Statement: [{Effect: Allow, Principal: {Service: bedrock.amazonaws.com}, Action: sts:AssumeRole}]
      Policies:
        - PolicyName: kb
          PolicyDocument:
            Version: "2012-10-17"
            Statement: [{Effect: Allow, Action: bedrock:InvokeModel, Resource: RESOURCE}]
"""


def test_only_the_knowledge_base_service_role_may_embed_with_a_foundation_model():
    embed = KB_ROLE.replace("RESOURCE", "!Sub 'arn:aws:bedrock:${AWS::Region}::foundation-model/amazon.titan-embed-text-v2:0'")
    assert _generate(TEMPLATE + embed).kit
    with pytest.raises(KitRefused, match="KnowledgeBaseRole/kb grants bedrock:InvokeModel"):
        _generate(TEMPLATE + KB_ROLE.replace("RESOURCE", "'*'"))
    agent_role = embed.replace("Service: bedrock.amazonaws.com", "Service: bedrock-agentcore.amazonaws.com")
    with pytest.raises(KitRefused, match="models are called through the Gateway only"):
        _generate(TEMPLATE + agent_role)


def test_the_kit_envelope_is_dsse_over_the_kit_json_with_the_package_key():
    import base64
    import hashlib

    from agentic_harness.shared.config.canonical import canonical_bytes
    from agentic_harness.shared.config.signed import SignedEnvelope, dsse_pae
    from agentic_harness_delivery.deployment.hookup_kit import KIT_PAYLOAD_TYPE

    kms = FakeKms()
    kit = _generate(signer=AwsKmsManifestSigner(key_arn=PACKAGE_KEY, region_name="us-west-2", client=kms))
    envelope = SignedEnvelope.model_validate_json(kit.envelope)
    payload = base64.b64decode(envelope.payload)
    assert envelope.payloadType == KIT_PAYLOAD_TYPE and payload == canonical_bytes(kit.kit)
    assert envelope.signatures[0].keyid == PACKAGE_KEY
    assert hashlib.sha256(dsse_pae(KIT_PAYLOAD_TYPE, payload)).digest() in kms.signed
    assert kit.files["declarations.json"] == "{}"


def test_the_kit_records_the_digest_of_each_guard_file_its_template_passed(tmp_path):
    guard = tmp_path / "use-case-dedicated-services.guard"
    guard.write_text("rule any { Resources exists }\n")
    checker = CfnLintGuardChecker((guard,))
    assert checker.rules == {guard.name: "sha256:" + hashlib.sha256(guard.read_bytes()).hexdigest()}

    class Recorded:
        rules = checker.rules

        def __call__(self, template):
            return []

    kit = generate_kit(_manifest(), [load_template(TEMPLATE)], profile=KitProfile(iam_analysis="report",
                       key_mode=KeyMode.PER_USE_CASE), control=CONTROL, checks=FakeChecks(),
                       template_checker=Recorded(), signer=_signer())
    assert json.loads(kit.files["kit-manifest.json"])["guard_rules"] == checker.rules
    assert json.loads(_generate().files["kit-manifest.json"])["guard_rules"] == {}  # none: the flow refuses it
