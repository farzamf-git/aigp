"""Local and isolated rungs for the per-stage hook-up flow (plan WP EXE-1, rule G10).

Hermetic: a fake DynamoDB table with conditional writes, a fake signature verifier and an
injected ``FixedClock``. No network, no wall clock.
"""
import base64
import copy
import hashlib
import json
import re
from datetime import UTC, datetime, timedelta

import pytest
from botocore.exceptions import ClientError
from fastapi import FastAPI
from fastapi.testclient import TestClient

from agentic_harness.core.clock import FixedClock
from agentic_harness.core.control_bundle import (
    ControlBundle,
    IdentityRules,
    KeysStorageRules,
    SinkRules,
)
from agentic_harness.core.control_catalog import (
    CiCdBaseline,
    CiGate,
    ControlCatalog,
    McpServerEntry,
    ToolPolicyRef,
)
from agentic_harness.shared.config.signed import EnvelopeSignature, SignedEnvelope, dsse_pae
from agentic_harness.shared.identity import PrincipalIdentity, PrincipalType
from agentic_harness_delivery.deployment.hookup_kit import (
    BindingState,
    HookupKit,
    KitArtifact,
    PlatformFact,
    PlatformFactsReceipt,
)
from apps.console.api.tests.aws_shapes import shaped
from apps.console.api.tests.contract_fixtures import load
from aigp_console_api.auth import ConsolePrincipal, resolve_principal
from aigp_console_api.build_review import IamAnalysisReport, IamCheck, IamFinding, RuleStatus
from aigp_console_api.hookup_routes import HookupFlowPort, hookup_router
from aigp_console_api.onboarding import hookup_flow as flow
from aigp_console_api.onboarding import hookup_lambda, leases
from aigp_console_api.onboarding.kit_verifier import (
    KIT_PAYLOAD_TYPE,
    KitVerificationError,
    verify_kit,
)
from aigp_console_api.onboarding.workflow_windows import profile_window_hours, stage_window_hours
from aigp_console_api.state import ConsoleState

T0 = datetime(2026, 11, 5, 9, 0, tzinfo=UTC)
KIT_KEY = "arn:aws:kms:us-west-2:111122223333:key/11111111-1111-1111-1111-111111111111"
BUNDLE_KEY = "arn:aws:kms:us-west-2:111122223333:key/22222222-2222-2222-2222-222222222222"
DATA_KEY = "arn:aws:kms:us-west-2:111122223333:key/33333333-3333-3333-3333-333333333333"
BOUNDARY = "arn:aws:iam::111122223333:policy/aigp-control-boundary"
LOGS = "arn:aws:logs:us-west-2:111122223333:log-group:/aigp/probe"
PROVIDER = "arn:aws:bedrock-agentcore:us-west-2:111122223333:token-vault/default/oauth2credentialprovider/p"
RECORD = "arn:aws:bedrock-agentcore:us-west-2:111122223333:registry/r1"


# --- fakes ---------------------------------------------------------------------------------------


class FakeTable:
    """DynamoDB Table fake with the two conditions the approval table uses."""

    def __init__(self):
        self.items = {}

    def get_item(self, *, Key, ConsistentRead):
        """Return a copy of the item; reads must be consistent."""
        assert ConsistentRead is True
        item = self.items.get((Key["pk"], Key["sk"]))
        return {"Item": dict(item)} if item else {}

    def put_item(self, *, Item, ConditionExpression, ExpressionAttributeValues=None):
        """Store the item if its condition holds, else raise ConditionalCheckFailed."""
        key = (Item["pk"], Item["sk"])
        current = self.items.get(key)
        ok = current is None if ConditionExpression == "attribute_not_exists(pk)" else (
            current is not None and current["approval_seq"] == ExpressionAttributeValues[":expected"])
        if not ok:
            raise ClientError({"Error": {"Code": "ConditionalCheckFailedException"}}, "PutItem")
        self.items[key] = dict(Item)


class FakeVerifier:
    """Stands in for KMS Verify: the signature is sha256(key id + signed bytes)."""

    def verify(self, payload, *, signature, key_id, algorithm):
        """Check the fake SHA-256 signature for the key."""
        if signature != hashlib.sha256(key_id.encode() + payload).digest():
            raise ValueError("bad signature")


def sign(payload: bytes, key=KIT_KEY, payload_type=KIT_PAYLOAD_TYPE) -> bytes:
    """A DSSE envelope over the payload with a fake signature for the key."""
    signature = hashlib.sha256(key.encode() + dsse_pae(payload_type, payload)).digest()
    return SignedEnvelope(payloadType=payload_type, payload=base64.b64encode(payload).decode(), signatures=(
        EnvelopeSignature(keyid=key, sig=base64.b64encode(signature).decode()),)).model_dump_json().encode()


TEMPLATE = {
    "Resources": {
        "Data": {"Type": "AWS::DynamoDB::Table", "Properties": {"SSESpecification": {"KMSMasterKeyId": {"Ref": "DataKey"}}}},
        "Role": {"Type": "AWS::IAM::Role", "Properties": {"PermissionsBoundary": BOUNDARY, "Policies": [
            {"PolicyDocument": {"Statement": [{"Effect": "Allow", "Action": ["dynamodb:GetItem"], "Resource": "*"}]}}]}},
        # The kit's one registry artifact (hookup_kit.registry_artifacts): its Runtime behind a Gateway target.
        "RuntimeTarget": {"Type": "AWS::BedrockAgentCore::GatewayTarget", "Properties": {
            "TargetConfiguration": {"Http": {"AgentcoreRuntime": {"Arn": "runtime"}}}}},
    },
    "Outputs": {"DataKey": {"Value": {"Ref": "DataKey"}}},
}
DECLARATIONS = flow.KitDeclarations(log_group_arns=(LOGS,))


def artifacts(template=TEMPLATE, declarations=DECLARATIONS, guard_rules=None):
    # kit-manifest.json as the generator writes it: the guard files the template passed (AIGP's own by default).
    """The kit's template, declarations and manifest files as the kit generator writes them."""
    manifest = {"guard_rules": flow.kit_guard_rules() if guard_rules is None else guard_rules}
    return {"template.json": json.dumps(template).encode(), "declarations.json": declarations.model_dump_json().encode(),
            "kit-manifest.json": json.dumps(manifest).encode()}


def bundle(**changes):
    """The hub control bundle with field overrides."""
    values = dict(bundle_id="hub", version=3, scope_ref="hub:aigp", stages=("dev", "test", "prod"),
                  denied_iam_actions=("iam:CreateUser", "kms:ScheduleKeyDeletion"),
                  sinks=SinkRules(log_group_arns=(LOGS,)), identity=IdentityRules(),
                  keys_storage=KeysStorageRules(kms_key_arns=(DATA_KEY,)))
    return ControlBundle(**{**values, **changes})


def hub(the_bundle=None, steps=("preflight", "apply", "read_back")):
    """The hub catalog for the bundle with the given flow steps."""
    the_bundle = the_bundle or bundle()
    return ControlCatalog(bundle_ref=the_bundle.ref, bundle_digest=the_bundle.digest, level="hub",
                          allowed_regions=("us-west-2",), ci_cd=CiCdBaseline(
                              ci_required_gates=(CiGate.TESTS,), cd_stages=("dev", "test", "prod"), flow_steps=steps,
                              promotion_approval_required=True, rollback_rule_ref="rollback:v1",
                              retirement_rule_ref="retire:v1"))


def kit(the_bundle=None, files=None, **changes):
    """A hook-up kit bound to the bundle, with file and field overrides."""
    the_bundle = the_bundle or bundle()
    files = files or artifacts()
    values = dict(kit_id="kit-1", use_case_ref="use-case:probe", agent_ref="agent:probe", package_ref="pkg:probe@1",
                  package_digest="sha256:" + "b" * 64, signing_key_ref=KIT_KEY, control_bundle_ref=the_bundle.ref,
                  approved_bundle_version=the_bundle.version, control_bundle_digest=the_bundle.digest, release_seq=2,
                  stages=("dev", "test", "prod"),
                  artifacts=tuple(KitArtifact(name=name, digest="sha256:" + hashlib.sha256(body).hexdigest())
                                  for name, body in sorted(files.items())))
    return HookupKit(**{**values, **changes})


def kit_bytes(the_kit):
    """The kit's JSON bytes."""
    return the_kit.model_dump_json().encode()


KEYS = {"hookup-kit": KIT_KEY, "control-bundle": BUNDLE_KEY}
VERIFIERS = {KIT_KEY: FakeVerifier()}


def iam_report(the_kit, findings=()):
    """An IAM analysis report for the kit's plan with the given findings."""
    return IamAnalysisReport(subject_kind="plan", subject_digest=the_kit.digest, checks_run=(
        IamCheck.VALIDATE_POLICY, IamCheck.PERMISSIONS_BOUNDARY, IamCheck.ACCESS_NOT_GRANTED, IamCheck.NO_NEW_ACCESS),
        denied_actions=("iam:CreateUser",), findings=findings)


# --- the one stage window (G10) ------------------------------------------------------------------


def test_the_default_window_is_the_bundle_editions_and_never_hardening_toml(monkeypatch):
    assert profile_window_hours("4") == 4
    monkeypatch.setenv("AIGP_HARDENING_MODE", "demo")
    with pytest.raises(ValueError, match="1 to 8"):  # no edition value yet: fail closed
        profile_window_hours(None)


@pytest.mark.parametrize("value", [0, 9, -1])
def test_a_hub_value_outside_1_to_8_hours_is_refused(value):
    with pytest.raises(ValueError, match="1 to 8"):
        stage_window_hours(4, hub_hours=value)


def test_the_console_window_is_the_hub_heads_edition(monkeypatch, hub_edition):
    """T10.4: the Console's routes read OnboardingWindowHours from the verified hub head; the env copy is ignored."""
    from aigp_console_api.control_bundles import EditionValueUnset
    from aigp_console_api.onboarding.workflow_windows import head_window_hours

    monkeypatch.setenv("AIGP_ONBOARDING_WINDOW_HOURS", "8")
    hub_edition["OnboardingWindowHours"] = "2"
    assert head_window_hours() == 2
    hub_edition.clear()
    with pytest.raises(EditionValueUnset):  # a head without it refuses (fail closed)
        head_window_hours()


def test_the_hookup_lambda_switches_are_the_hub_heads_edition(monkeypatch, hub_edition):
    """T10.4 part 3: the TaskFunction's window and IamAnalysis come from the verified hub head; stale env is ignored."""
    from aigp_console_api.control_bundles import EditionValueUnset

    stale = {"AIGP_ONBOARDING_WINDOW_HOURS": "8", "AIGP_IAM_ANALYSIS": "block", "AIGP_GUARDRAILS": "hub:np"}
    hub_edition.update({"OnboardingWindowHours": "2", "IamAnalysis": "report"})
    switches = hookup_lambda.head_switches(stale)
    assert switches["window_hours"] == 2 and switches["iam_analysis"]() == "report"
    for name in ("OnboardingWindowHours", "IamAnalysis"):
        edition = dict(hub_edition)
        hub_edition.pop(name)
        with pytest.raises(EditionValueUnset, match=name):  # a head without the value refuses (fail closed)
            hookup_lambda.head_switches(stale)
        hub_edition.update(edition)


def test_a_spoke_may_only_shorten_the_hub_window():
    with pytest.raises(ValueError, match="only shorten"):
        stage_window_hours(4, hub_hours=6, spoke_hours=7)
    assert stage_window_hours(4, hub_hours=6, spoke_hours=2) == 2
    assert stage_window_hours(8) == 8


def test_a_stage_window_value_is_honoured_per_stage():  # D11
    assert [stage_window_hours(8, hub_hours=h) for h in (1, 4, 8)] == [1, 4, 8]


@pytest.fixture
def table():
    return flow.ApprovalTable(FakeTable())


DIGEST = "sha256:" + "c" * 64
IDS = {"use_case_ref": "use-case:probe", "stage": "dev", "kit_digest": DIGEST}


def approve(table, clock=FixedClock(T0), hours=4, **changes):
    """Record a hook-up approval at the clock's time for the given window."""
    return flow.record_approval(table, **{**IDS, **changes}, approved_by="actor:approver", prepared_by="actor:preparer",
                                clock=clock, window_hours=hours)


def test_read_back_at_3h59_runs_under_the_first_approval_and_apply_after_not_after_is_refused(table):
    approval = approve(table)
    assert flow.require_approval(table, **IDS, clock=FixedClock(T0 + timedelta(hours=3, minutes=59))) == approval
    with pytest.raises(flow.ApprovalExpired):
        flow.require_approval(table, **IDS, clock=FixedClock(approval.not_after))
    with pytest.raises(flow.ApprovalExpired):
        flow.require_approval(table, **IDS, clock=FixedClock(approval.not_after + timedelta(seconds=1)))
    assert flow.require_approval(table, **IDS, clock=FixedClock(approval.not_after - timedelta(seconds=1)))


def test_a_retry_inside_the_window_reuses_the_approval_and_another_digest_is_refused(table):
    first = approve(table)
    again = approve(table, clock=FixedClock(T0 + timedelta(hours=1)))
    assert again == first and again.kit_digest == DIGEST and len(table._table.items) == 1
    with pytest.raises(flow.ApprovalMissing):
        flow.require_approval(table, **{**IDS, "kit_digest": "sha256:" + "d" * 64}, clock=FixedClock(T0))


def test_a_failed_apply_leaves_not_after_unchanged(table):
    approval = approve(table)
    flow.require_approval(table, **IDS, clock=FixedClock(T0 + timedelta(hours=1)))  # then the apply fails
    assert flow.require_approval(table, **IDS, clock=FixedClock(T0 + timedelta(hours=2))).not_after == approval.not_after


def test_the_approver_may_not_be_the_preparer(table):
    with pytest.raises(ValueError, match="preparer"):
        flow.record_approval(table, **IDS, approved_by="actor:same", prepared_by="actor:same", clock=FixedClock(T0),
                             window_hours=4)


def test_reapproval_after_expiry_binds_the_same_digest_and_returns_the_parked_token(table):
    first = approve(table)
    later = FixedClock(first.not_after + timedelta(minutes=5))
    with pytest.raises(flow.ApprovalExpired):
        flow.require_approval(table, **IDS, clock=later)
    flow.park_for_reapproval(table, **IDS, task_token="token-1")
    with pytest.raises(flow.ApprovalMissing):
        flow.reapprove(table, **{**IDS, "kit_digest": "sha256:" + "d" * 64}, approved_by="actor:approver",
                       prepared_by="actor:preparer", clock=later, window_hours=4)
    with pytest.raises(ValueError, match="preparer"):
        flow.reapprove(table, **IDS, approved_by="actor:preparer", prepared_by="actor:preparer", clock=later,
                       window_hours=4)
    fresh, token = flow.reapprove(table, **IDS, approved_by="actor:approver-2", prepared_by="actor:preparer",
                                  clock=later, window_hours=4)
    assert token == "token-1" and fresh.kit_digest == DIGEST and fresh.task_token == "token-1"  # kept until resumed
    assert flow.require_approval(table, **IDS, clock=later) == fresh
    assert flow.clear_task_token(table, fresh) and flow.require_approval(table, **IDS, clock=later).task_token is None
    assert not flow.clear_task_token(table, fresh)  # a newer write wins the CAS


def test_an_expired_approval_is_not_renewed_by_recording_again(table):
    first = approve(table)
    with pytest.raises(flow.ApprovalExpired):
        approve(table, clock=FixedClock(first.not_after))


def test_an_approval_in_the_execution_input_is_ignored(table):
    deps = lambda_deps(table)
    forged = {"approval": {"not_after": "2099-01-01T00:00:00Z"}, "step": "approval", **IDS}
    with pytest.raises(flow.ApprovalMissing):
        hookup_lambda.dispatch(forged, deps)


def test_changing_the_window_value_does_not_change_the_token_lifetime():
    """The window is read only by the flow; the Console template's token validity does not follow it."""
    from pathlib import Path

    console = (Path(__file__).resolve().parents[2] / "infra/templates/console.yaml").read_text()
    uses = [line.strip() for line in console.splitlines() if "${OnboardingWindowHours}" in line or "!Ref OnboardingWindowHours" in line]
    assert uses == []  # T10.4: the Console reads the window from the verified hub head, not a parameter
    assert stage_window_hours(8) != stage_window_hours(2)  # the window moves; nothing derives a token from it


# --- execution names and the resolved CD -----------------------------------------------------------


def test_execution_name_is_deterministic_and_at_most_80_characters():
    assert flow.execution_name("use-case:probe", "dev", 3) == "use-case-probe-dev-3"
    long = flow.execution_name("u" * 200, "prod", 12)
    assert len(long) <= 80 and long.endswith("-prod-12") and long == flow.execution_name("u" * 200, "prod", 12)
    assert flow.execution_name("u" * 200, "prod", 12) != flow.execution_name("u" * 199 + "v", "prod", 12)


def test_resolved_cd_steps_add_but_never_remove_or_reorder_a_hub_step():
    baseline = hub().ci_cd
    assert flow.resolved_cd_steps(baseline) == ("preflight", "apply", "read_back")
    assert flow.resolved_cd_steps(baseline, ("preflight", "apply", "read_back", "test_call"))[-1] == "test_call"
    with pytest.raises(ValueError, match="never remove"):
        flow.resolved_cd_steps(baseline, ("preflight", "read_back"))
    with pytest.raises(ValueError, match="never remove"):
        flow.resolved_cd_steps(baseline, ("apply", "preflight", "read_back"))
    with pytest.raises(ValueError, match="fails closed"):
        flow.resolved_cd_steps(baseline, ("preflight", "apply", "read_back", "skip_tests"))


# --- leases (T6 part 2, T8, C1, C3) --------------------------------------------------------------


def take(documents, clock, attempt=1, release=2, digest=DIGEST, stage="dev"):
    """Acquire the hook-up lease for an attempt."""
    return leases.acquire(documents, use_case_ref="use-case:probe", stage=stage, kit_digest=digest,
                          release_seq=release, attempt_seq=attempt, clock=clock, ttl=timedelta(hours=1))


def test_duplicate_dispatch_is_a_no_op_and_a_second_promotion_is_refused():
    documents, clock = {}, FixedClock(T0)
    first = take(documents, clock)
    assert take(documents, clock) == first  # C1
    with pytest.raises(leases.LeaseRefused, match="held by attempt 1"):
        take(documents, clock, attempt=2)


def test_a_stale_release_seq_is_refused():
    documents, clock = {}, FixedClock(T0)
    take(documents, clock, release=3)
    with pytest.raises(leases.LeaseRefused, match="older"):
        take(documents, clock, attempt=2, release=2)


def test_an_expired_lease_is_taken_over_only_after_the_reconciler_reads_the_provider_state():
    documents, clock = {}, FixedClock(T0)
    take(documents, clock)
    later = clock.advanced(timedelta(hours=2))
    with pytest.raises(leases.LeaseRefused, match="reconciler"):
        take(documents, later, attempt=2)
    seen = []
    assert leases.reconcile(documents, use_case_ref="use-case:probe", stage="dev", clock=later,
                            provider_settled=lambda lease: seen.append(lease) or False) is False
    assert seen and take.__name__  # the provider still runs: the lease stays
    assert not leases.reconcile(documents, use_case_ref="use-case:probe", stage="dev", clock=clock,
                                provider_settled=lambda lease: True)  # not expired: never freed
    assert leases.reconcile(documents, use_case_ref="use-case:probe", stage="dev", clock=later,
                            provider_settled=lambda lease: True)
    assert take(documents, later, attempt=2).attempt_seq == 2


def test_two_hookups_of_different_stages_at_the_same_time_both_hold_their_lease():
    documents, clock = {}, FixedClock(T0)
    take(documents, clock, stage="dev")
    take(documents, clock, stage="test")
    assert {key for key in documents} == {"stage-lease:use-case:probe:dev", "stage-lease:use-case:probe:test"}


def test_release_only_removes_the_owners_lease():
    documents, clock = {}, FixedClock(T0)
    lease = take(documents, clock)
    leases.release(documents, lease.model_copy(update={"attempt_seq": 9}))
    assert documents
    leases.release(documents, lease)
    assert not documents


# --- kit verifier --------------------------------------------------------------------------------


def test_a_signed_kit_with_matching_artifacts_and_pin_verifies():
    the_kit = kit()
    assert verify_kit(sign(kit_bytes(the_kit)), key_by_artifact_type=KEYS, verifiers=VERIFIERS,
                      artifacts=artifacts(), pinned_digest=the_kit.digest) == the_kit


@pytest.mark.parametrize("case", ["bundle_key", "bad_signature", "pin", "artifact", "shared_key", "kit_names_other_key"])
def test_the_kit_verifier_refuses(case):
    the_kit = kit()
    envelope, keys, files, pin = sign(kit_bytes(the_kit)), KEYS, artifacts(), the_kit.digest
    verifiers = VERIFIERS
    if case == "bundle_key":
        envelope, verifiers = sign(kit_bytes(the_kit), key=BUNDLE_KEY), {**VERIFIERS, BUNDLE_KEY: FakeVerifier()}
    elif case == "bad_signature":
        envelope = envelope.replace(b'"sig":"', b'"sig":"AA')
    elif case == "pin":
        pin = "sha256:" + "f" * 64
    elif case == "artifact":
        files = {**files, "template.json": b"{}"}
    elif case == "shared_key":
        keys = {"hookup-kit": KIT_KEY, "control-bundle": KIT_KEY}
    elif case == "kit_names_other_key":
        envelope = sign(kit_bytes(kit(signing_key_ref=BUNDLE_KEY)))
    with pytest.raises(KitVerificationError):
        verify_kit(envelope, key_by_artifact_type=keys, verifiers=verifiers, artifacts=files, pinned_digest=pin)


# --- preflight ------------------------------------------------------------------------------------


def run_preflight(template=TEMPLATE, parameters=None, declarations=DECLARATIONS, report="default", iam_analysis="report",
                  the_bundle=None, the_hub=None, stage="dev", **kit_changes):
    """Run the hook-up preflight on a kit, template and bundle and return its report."""
    the_bundle = the_bundle or bundle()
    the_kit = kit(the_bundle, artifacts(template, declarations), **kit_changes)
    return flow.preflight(kit=the_kit, stage=stage, template=template,
                          parameters={"DataKey": DATA_KEY} if parameters is None else parameters,
                          bundle=the_bundle, hub=the_hub or hub(the_bundle), declarations=declarations,
                          iam_report=iam_report(the_kit) if report == "default" else report, iam_analysis=iam_analysis,
                          boundary_arn=BOUNDARY)


def failed(report):
    """The blocking rule IDs that are not met."""
    return {item.rule_id for item in report.results if item.blocking and item.status is not RuleStatus.MET}


def test_a_clean_kit_passes_preflight_and_names_every_check():
    report = run_preflight()
    assert report.passed, failed(report)
    assert {"hub:bundle_pin", "hub:stage", "hub:ci_cd", "hub:key:Data", "iam:boundary:Role"} <= {
        item.rule_id for item in report.results}


@pytest.mark.parametrize("iam_analysis", ["report", "block"])
def test_a_kit_role_without_the_boundary_or_with_a_denied_action_is_refused_in_both_profiles(iam_analysis):
    role = {"Type": "AWS::IAM::Role", "Properties": {"Policies": [{"PolicyDocument": {"Statement": [
        {"Effect": "Allow", "Action": "iam:Create*", "Resource": "*"}]}}]}}
    report = run_preflight(template={**TEMPLATE, "Resources": {**TEMPLATE["Resources"], "Role": role}},
                           iam_analysis=iam_analysis)
    assert {"iam:boundary:Role", "iam:denied_actions:Role"} <= failed(report)


def test_advisory_iam_findings_block_only_in_production():
    the_bundle = bundle()
    the_kit = kit(the_bundle)
    finding = (IamFinding(check=IamCheck.NO_NEW_ACCESS, resource_ref="Role"),)
    for mode, passed in (("report", True), ("block", False)):
        report = flow.preflight(kit=the_kit, stage="dev", template=TEMPLATE, parameters={"DataKey": DATA_KEY},
                                bundle=the_bundle, hub=hub(the_bundle), declarations=DECLARATIONS,
                                iam_report=iam_report(the_kit, finding), iam_analysis=mode, boundary_arn=BOUNDARY)
        assert report.passed is passed


@pytest.mark.parametrize(("parameters", "properties"), [
    ({"DataKey": "arn:aws:kms:us-west-2:111122223333:key/99999999-9999-9999-9999-999999999999"}, None),
    ({}, {"SSESpecification": {"KMSMasterKeyId": {"Fn::GetAtt": ["OwnKey", "Arn"]}}}),
    ({}, {}),
])
def test_the_gate_key_check_refuses_an_unencrypted_or_unapproved_key(parameters, properties):
    template = json.loads(json.dumps(TEMPLATE))
    if properties is not None:
        template["Resources"]["Data"]["Properties"] = properties
    assert "hub:key:Data" in failed(run_preflight(template=template, parameters=parameters))


def test_a_use_case_key_is_approved_by_its_record_and_tags_with_the_hub_listing_only_the_platform_key():
    """Decision 14, T8.16: the hub lists only the platform key; the kit's key is approved when the use case's approved
    record names it and its aigp:use-case-ref tag names the use case. A key the record does not name, another use
    case's tag, an unreadable tag (AccessDenied: not a use-case key) or no check refuses."""
    own = "arn:aws:kms:us-west-2:111122223333:key/44444444-4444-4444-4444-444444444444"

    class Kms:
        def __init__(self, tags=None):
            self.tags = tags

        def list_resource_tags(self, KeyId):
            if self.tags is None:
                raise ClientError({"Error": {"Code": "AccessDeniedException"}}, "ListResourceTags")
            return {"Tags": [{"TagKey": key, "TagValue": value} for key, value in self.tags.items()]}

    def status(check):
        return flow.key_results(TEMPLATE, KeysStorageRules(kms_key_arns=(DATA_KEY,)), {"DataKey": own},
                                use_case_key=check)[0].status

    ref = "use-case:probe"
    tagged = Kms({"aigp:use-case-ref": ref})
    assert status(hookup_lambda.use_case_key_check(tagged, ref, own)) is RuleStatus.MET
    for record_key in (DATA_KEY, None):  # tagged for the use case, but not the key its record names
        assert status(hookup_lambda.use_case_key_check(tagged, ref, record_key)) is RuleStatus.MISSING
    for kms in (Kms({"aigp:use-case-ref": "use-case:other"}), Kms(), Kms({}), None):
        assert status(hookup_lambda.use_case_key_check(kms, ref, own)) is RuleStatus.MISSING
    assert status(None) is RuleStatus.MISSING


def test_an_encryption_required_type_aigp_cannot_read_is_unknown_and_blocks():
    the_bundle = bundle(keys_storage=KeysStorageRules(kms_key_arns=(DATA_KEY,),
                                                      encryption_required_resource_types=("AWS::Kinesis::Stream",)))
    template = {**TEMPLATE, "Resources": {**TEMPLATE["Resources"], "S": {"Type": "AWS::Kinesis::Stream"}}}
    report = run_preflight(template=template, the_bundle=the_bundle)
    assert "hub:key:S" in failed(report)


def test_undeclared_sinks_and_identity_rules_are_refused():
    report = run_preflight(declarations=flow.KitDeclarations(log_group_arns=("arn:aws:logs:x:1:log-group:other",),
                                                              idp_refs=("idp:unknown",), on_behalf_of=True))
    assert {"hub:sinks:log_groups", "hub:identity:idps", "hub:identity:on_behalf_of"} <= failed(report)


def test_a_kit_pinned_to_another_bundle_version_or_stage_is_refused():
    assert "hub:bundle_pin" in failed(run_preflight(approved_bundle_version=2))
    assert "hub:stage" in failed(run_preflight(stage="qa"))


def test_no_iam_report_or_a_report_on_another_subject_is_unknown_and_blocks():
    assert "iam:validate_policy" in failed(run_preflight(report=None))
    other = IamAnalysisReport(subject_kind="kit", subject_digest="sha256:" + "e" * 64,
                              checks_run=(IamCheck.VALIDATE_POLICY,))
    assert "iam:validate_policy" in failed(run_preflight(report=other))


def test_a_change_set_that_edits_a_create_time_only_property_or_replaces_data_is_refused():
    changes = [
        {"ResourceChange": {"Action": "Modify", "ResourceType": "AWS::DynamoDB::Table", "LogicalResourceId": "T",
                            "Replacement": "False", "Details": [{"Target": {"Attribute": "Properties", "Name": "KeySchema"}}]}},
        {"ResourceChange": {"Action": "Modify", "ResourceType": "AWS::KMS::Key", "LogicalResourceId": "K",
                            "Replacement": "True", "Details": [{"Target": {"Attribute": "Properties", "Name": "Description"}}]}},
        {"ResourceChange": {"Action": "Modify", "ResourceType": "AWS::Lambda::Function", "LogicalResourceId": "F",
                            "Replacement": "True", "Details": []}},
    ]
    assert {item.rule_id for item in flow.change_set_results(changes)} == {
        "hub:create_time_only:T", "hub:create_time_only:K"}
    assert flow.change_set_results(changes[2:])[0].status is RuleStatus.MET


def test_the_change_set_review_reads_x1s_list_and_fails_closed_without_it(tmp_path, monkeypatch):
    assert "AWS::KMS::Key" in flow.load_create_time_only()["properties"]
    monkeypatch.setenv("AIGP_CREATE_TIME_ONLY_FILE", str(tmp_path / "missing.yaml"))
    (result,) = flow.change_set_results([])
    assert result.status is RuleStatus.UNKNOWN and result.blocking


# --- read back (D6, D7) ----------------------------------------------------------------------------


def receipt(value=DATA_KEY):
    """A platform facts receipt with the given data key."""
    return PlatformFactsReceipt(receipt_id="r", kit_digest=DIGEST, stage="dev", account_id="111122223333",
                                region="us-west-2", release_seq=2, attempt_seq=1, client_config_version=1,
                                facts=(PlatformFact(name="DataKey", value=value),), observed_at=T0)


EXPECTED = {"DataKey": "sha256:" + hashlib.sha256(DATA_KEY.encode()).hexdigest()}


def test_the_binding_is_created_quarantined_and_only_read_back_verifies_it():
    documents = {}
    flow.create_quarantined_binding(documents, use_case_ref="use-case:probe", stage="dev", client_ref="client-1")
    assert flow.binding_state(documents, use_case_ref="use-case:probe", stage="dev") is BindingState.QUARANTINED
    verified = flow.read_back(receipt(), use_case_ref="use-case:probe", expected_fact_digests=EXPECTED, documents=documents)
    assert verified.binding_state is BindingState.VERIFIED
    assert flow.binding_state(documents, use_case_ref="use-case:probe", stage="dev") is BindingState.VERIFIED


def test_a_live_fact_that_differs_after_apply_keeps_the_binding_quarantined():
    documents = {}
    flow.create_quarantined_binding(documents, use_case_ref="use-case:probe", stage="dev", client_ref="client-1")
    with pytest.raises(flow.PreflightFailed, match="DataKey"):
        flow.read_back(receipt("arn:other"), use_case_ref="use-case:probe", expected_fact_digests=EXPECTED,
                       documents=documents)
    assert flow.binding_state(documents, use_case_ref="use-case:probe", stage="dev") is BindingState.QUARANTINED


def test_a_failed_read_back_moves_an_earlier_verified_binding_back_to_quarantined():
    """A re-run whose live facts are off the plan must not leave the earlier VERIFIED binding (put_once keeps it)."""
    documents = {}
    flow.create_quarantined_binding(documents, use_case_ref="use-case:probe", stage="dev", client_ref="client-1")
    flow.read_back(receipt(), use_case_ref="use-case:probe", expected_fact_digests=EXPECTED, documents=documents)
    assert flow.binding_state(documents, use_case_ref="use-case:probe", stage="dev") is BindingState.VERIFIED
    flow.create_quarantined_binding(documents, use_case_ref="use-case:probe", stage="dev", client_ref="client-1")
    with pytest.raises(flow.PreflightFailed, match="DataKey"):
        flow.read_back(receipt("arn:other"), use_case_ref="use-case:probe", expected_fact_digests=EXPECTED,
                       documents=documents)
    assert flow.binding_state(documents, use_case_ref="use-case:probe", stage="dev") is BindingState.QUARANTINED
    assert documents[flow.binding_ref("use-case:probe", "dev")].version == 3


# --- spoke MCP servers (v25) -----------------------------------------------------------------------


def spoke_catalog(**server):
    """A spoke catalog under hub@3 with one MCP server."""
    the_bundle = bundle(bundle_id="spoke-a", hub_ref="hub@3")
    entry = dict(server_id="search", level="spoke", endpoint="https://mcp.example.com/mcp", registry_record_arn=RECORD,
                 tool_policies=(ToolPolicyRef(tool_name="search", engine="cedar", policy_ref="policy:search"),),
                 allowed_spoke_refs=("spoke-a",))
    return ControlCatalog(bundle_ref=the_bundle.ref, bundle_digest=the_bundle.digest, level="spoke",
                          mcp_servers=(McpServerEntry(**{**entry, **server}),))


def test_a_spoke_mcp_server_becomes_one_gateway_target_with_outbound_credentials_and_its_tool_list():
    (target,) = flow.spoke_mcp_targets(spoke_catalog(), spoke_ref="spoke-a", use_case_ref="use-case:probe",
                                       server_ids=("search",), credential_providers={"search": PROVIDER},
                                       region="us-west-2", record_status=lambda arn: "APPROVED")
    request = flow.create_gateway_target_request("gw-1", target, kit_digest=DIGEST)
    assert request["targetConfiguration"]["mcp"]["mcpServer"]["endpoint"] == "https://mcp.example.com/mcp"
    assert request["credentialProviderConfigurations"][0]["credentialProvider"]["oauthCredentialProvider"][
        "providerArn"] == PROVIDER
    assert target.tool_names == ("search",) and target.policy_refs == ("policy:search",)
    assert request == flow.create_gateway_target_request("gw-1", target, kit_digest=DIGEST)  # retry is idempotent


def test_a_runtime_hosted_server_uses_the_runtime_invocation_endpoint():
    arn = "arn:aws:bedrock-agentcore:us-west-2:111122223333:runtime/mcp-1"
    (target,) = flow.spoke_mcp_targets(spoke_catalog(endpoint=None, server_arn=arn), spoke_ref="spoke-a",
                                       use_case_ref="use-case:probe", server_ids=("search",),
                                       credential_providers={"search": PROVIDER}, region="us-west-2",
                                       record_status=lambda arn: "APPROVED")
    assert target.endpoint.startswith("https://bedrock-agentcore.us-west-2.amazonaws.com/runtimes/arn%3Aaws")


@pytest.mark.parametrize(("server", "spoke_ref", "providers"), [
    ({}, "spoke-b", {"search": PROVIDER}),
    ({"allowed_use_case_refs": ("use-case:other",)}, "spoke-a", {"search": PROVIDER}),
    ({}, "spoke-a", {}),
])
def test_spoke_mcp_servers_outside_the_catalog_rules_are_refused(server, spoke_ref, providers):
    with pytest.raises(ValueError):
        flow.spoke_mcp_targets(spoke_catalog(**server), spoke_ref=spoke_ref, use_case_ref="use-case:probe",
                               server_ids=("search",), credential_providers=providers, region="us-west-2",
                               record_status=lambda arn: "APPROVED")


def test_a_spoke_mcp_server_is_wired_only_when_its_registry_record_is_approved():
    # The record's own GetRegistryRecord status decides, not the catalog's self-declared lifecycle.
    seen = []
    with pytest.raises(ValueError, match="record not approved for search"):
        flow.spoke_mcp_targets(spoke_catalog(), spoke_ref="spoke-a", use_case_ref="use-case:probe",
                               server_ids=("search",), credential_providers={"search": PROVIDER}, region="us-west-2",
                               record_status=lambda arn: seen.append(arn) or "PENDING_APPROVAL")
    assert seen == [RECORD]


def test_shared_hub_servers_are_not_wired_per_spoke():
    with pytest.raises(ValueError, match="E1"):
        flow.spoke_mcp_targets(hub(), spoke_ref="spoke-a", use_case_ref="u", server_ids=(), credential_providers={},
                               region="us-west-2", record_status=lambda arn: "APPROVED")


def test_an_orphaned_lease_is_taken_over_at_once_only_when_its_holder_settled():
    documents, clock = {}, FixedClock(T0)
    take(documents, clock)
    seen = []
    with pytest.raises(leases.LeaseRefused, match="held by attempt 1"):  # holder running or stack changing
        leases.acquire(documents, use_case_ref="use-case:probe", stage="dev", kit_digest=DIGEST, release_seq=2,
                       attempt_seq=2, clock=clock, ttl=timedelta(hours=1),
                       holder_settled=lambda lease: seen.append(lease.attempt_seq) or False)
    assert seen == [1]
    taken = leases.acquire(documents, use_case_ref="use-case:probe", stage="dev", kit_digest=DIGEST, release_seq=2,
                           attempt_seq=2, clock=clock, ttl=timedelta(hours=1), holder_settled=lambda lease: True)
    assert taken.attempt_seq == 2 and taken.version == 2  # no wait for lease_until
    with pytest.raises(leases.LeaseRefused, match="older"):  # a stale release is refused before the provider read
        leases.acquire(documents, use_case_ref="use-case:probe", stage="dev", kit_digest=DIGEST, release_seq=1,
                       attempt_seq=3, clock=clock, ttl=timedelta(hours=1), holder_settled=lambda lease: True)


@shaped("stepfunctions")
class FakeExecutions:
    """Fake Step Functions client reporting one execution status."""
    def __init__(self, status):
        self.status, self.calls = status, []

    def describe_execution(self, *, executionArn):
        """Record the call and return the status."""
        self.calls.append(executionArn)
        return {"status": self.status}


@shaped("cloudformation")
class FakeStacks:
    """Fake CloudFormation client reporting one stack status or error."""
    def __init__(self, status=None, error=None):
        self.status, self.error, self.calls = status, error, []

    def describe_stacks(self, *, StackName):
        """Record the call and return the status, or raise the error."""
        self.calls.append(StackName)
        if self.error:
            raise self.error
        return {"Stacks": [{"StackStatus": self.status}]}


OWN_ARN = "arn:aws:states:us-west-2:111122223333:execution:HookupFlow-x:use-case-probe-dev-3"


@pytest.mark.parametrize("execution, stack, taken", [
    ("FAILED", FakeStacks(error=RuntimeError("Stack with id aigp-hookup-use-case-probe-dev does not exist")), True),
    ("TIMED_OUT", FakeStacks("UPDATE_ROLLBACK_COMPLETE"), True),
    ("ABORTED", FakeStacks("REVIEW_IN_PROGRESS"), True),  # a change set never executed
    ("RUNNING", FakeStacks("CREATE_COMPLETE"), False),
    ("PENDING_REDRIVE", FakeStacks("CREATE_COMPLETE"), False),
    ("FAILED", FakeStacks("UPDATE_ROLLBACK_IN_PROGRESS"), False),
    ("FAILED", FakeStacks("CREATE_IN_PROGRESS"), False),
])
def test_the_lease_step_takes_over_a_lease_left_by_a_terminal_run_with_a_settled_stack(table, execution, stack, taken):
    deps = lambda_deps(table)
    deps.executions, deps.stacks = FakeExecutions(execution), stack
    base = {**IDS, "use_case_ref": "use-case:probe", "release_seq": 2, "execution_arn": OWN_ARN}
    hookup_lambda.dispatch({**base, "step": "lease", "attempt_seq": 2}, deps)
    if taken:
        assert hookup_lambda.dispatch({**base, "step": "lease", "attempt_seq": 3}, deps)["owner_token"].endswith(":3")
    else:
        with pytest.raises(leases.LeaseRefused, match="held by attempt 2"):
            hookup_lambda.dispatch({**base, "step": "lease", "attempt_seq": 3}, deps)
    assert deps.executions.calls == [OWN_ARN.replace("dev-3", "dev-2")]


def test_an_unknown_provider_error_passes_through_and_no_clients_means_no_takeover(table):
    deps = lambda_deps(table)
    deps.executions, deps.stacks = FakeExecutions("FAILED"), FakeStacks(error=RuntimeError("AccessDenied"))
    base = {**IDS, "use_case_ref": "use-case:probe", "release_seq": 2, "execution_arn": OWN_ARN}
    hookup_lambda.dispatch({**base, "step": "lease", "attempt_seq": 2}, deps)
    with pytest.raises(RuntimeError, match="AccessDenied"):
        hookup_lambda.dispatch({**base, "step": "lease", "attempt_seq": 3}, deps)
    deps.executions = None
    with pytest.raises(leases.LeaseRefused, match="held by attempt 2"):
        hookup_lambda.dispatch({**base, "step": "lease", "attempt_seq": 3}, deps)


# --- the task Lambda --------------------------------------------------------------------------------


class FakeReader:
    """Fake pinned-object reader keyed by object key."""
    def __init__(self, objects):
        self.objects = objects

    def read(self, pin):
        """Return the object for the pin's key."""
        return self.objects[pin["key"]]


STAGE_ROLES = {stage: f"arn:aws:iam::111122223333:role/aigp-np-stage-{stage}-StageServiceRole-ABC{stage.upper()}"
               for stage in ("dev", "test", "prod")}
PREFIXES = {"dev": "probe", "test": "probetest", "prod": "probeprod"}
# S3: the flow keys each role by (use case, stage); the use case and prefix are the role's own tags.
KEYED_ROLES = {("use-case:probe", stage): hookup_lambda.StageRole(arn=arn, resource_prefix=PREFIXES[stage])
               for stage, arn in STAGE_ROLES.items()}


STAGE_REGISTRY = "arn:aws:agent-registry:us-west-2:111122223333:registry/devregistry01"
STAGE_REGISTRY_ID = "devregistry01"
ARTIFACT = "probe.RuntimeTarget"  # hookup_kit.registry_artifacts: <use case slug>.<Gateway target logical id>
RECORD_REF = {"record_id": "rec000000001", "name": ARTIFACT, "record_version": "1"}


class FakeRegistry:
    """GetRegistryRecord on one stage registry: the kit's agent record, APPROVED with the kit digest, unless changed."""

    def __init__(self, error=None, digest=None, **changes):
        self.error, self.calls = error, []
        self.record = {"recordId": "rec000000001", "name": ARTIFACT, "recordVersion": "1", "status": "APPROVED",
                       "customMetadata": {"artifact_digest": digest or kit(bundle()).digest}, **changes}

    def get_record(self, registry_id, record_id):
        """Record the call and return the record, or raise the configured error."""
        self.calls.append((registry_id, record_id))
        if self.error is not None:
            raise self.error
        return self.record


def lambda_deps(table, objects=None, clock=FixedClock(T0), stage_roles=KEYED_ROLES, registry=None):
    """Hook-up Lambda dependencies over fakes."""
    return hookup_lambda.Deps(approvals=table, documents={}, reader=FakeReader(objects or {}), key_by_artifact_type=KEYS,
                              verifiers=VERIFIERS, boundary_arn=BOUNDARY, window_hours=4, lease_ttl=timedelta(hours=1),
                              region="us-west-2", clock=clock, iam_analysis=lambda: "report", stage_roles=stage_roles,
                              registry=registry or FakeRegistry(),
                              stage_registries={stage: STAGE_REGISTRY_ID for stage in ("dev", "test", "prod")})


def preflight_event(the_kit, extra=None):
    """A preflight step event that pins the kit's objects."""
    def pin(key):
        return {"bucket": "kits", "key": key, "version_id": "v1", "sha256": "0" * 64}
    return {"step": "preflight", "use_case_ref": the_kit.use_case_ref, "stage": "dev", "kit_digest": the_kit.digest,
            "attempt_seq": 1, "inputs": {"kit_envelope": pin("kit"), "artifacts": {name: pin(name) for name in artifacts()},
                       "template_artifact": "template.json", "declarations_artifact": "declarations.json",
                       "bundle": pin("bundle"), "hub_catalog": pin("hub"), "iam_report": pin("iam"),
                       "live_preflight": pin("live-preflight"), "registry_record_ids": {ARTIFACT: RECORD_REF},
                       "parameters": {"DataKey": DATA_KEY, "AigpEnvironment": "np", "ResourcePrefix": "probe"},
                       **(extra or {})}}


def live_record(the_kit, *, failures=(), kit_digest=None, stage="dev"):
    """What probe_kit.py hookup-request pins: the deploy_preflight result of this kit's template for one stage."""
    template = json.loads(artifacts()["template.json"])
    sha = "sha256:" + hashlib.sha256(json.dumps(template, sort_keys=True, separators=(",", ":")).encode()).hexdigest()
    subject = {"template_sha256": sha, "stack": hookup_lambda.stack_name(the_kit.use_case_ref, stage, 1),
               "role": STAGE_ROLES[stage]}
    return json.dumps({"subject": subject, "failures": list(failures), "passed": not failures,
                       "kit_digest": kit_digest or the_kit.digest, "digest": "sha256:" + "a" * 64}).encode()


def preflight_objects(the_kit, the_bundle, live=None):
    """The stored objects a preflight reads: kit, artifacts, bundle and live facts."""
    return {"kit": sign(kit_bytes(the_kit)), **artifacts(), "bundle": the_bundle.model_dump_json().encode(),
            "hub": hub(the_bundle).model_dump_json().encode(), "iam": iam_report(the_kit).model_dump_json().encode(),
            "live-preflight": live_record(the_kit) if live is None else live}


def test_the_preflight_step_verifies_the_kit_and_returns_the_expected_live_fact_digests(table):
    the_bundle = bundle()
    the_kit = kit(the_bundle)
    result = hookup_lambda.dispatch(preflight_event(the_kit), lambda_deps(table, preflight_objects(the_kit, the_bundle)))
    assert result["expected_fact_digests"] == EXPECTED and result["report_digest"].startswith("sha256:")
    assert result["stack_name"] == "aigp-hookup-use-case-probe-dev" and result["change_set_name"] == "cs-use-case-probe-dev-1"
    assert result["template_url"] == "https://kits.s3.us-west-2.amazonaws.com/template.json?versionId=v1"
    assert result["cfn_parameters"] == [{"ParameterKey": "AigpEnvironment", "ParameterValue": "np"},
                                        {"ParameterKey": "DataKey", "ParameterValue": DATA_KEY},
                                        {"ParameterKey": "ResourcePrefix", "ParameterValue": "probe"}]
    assert result["role_arn"] == STAGE_ROLES["dev"]  # the flow's CreateChangeSet passes only this stage's role
    # Contract: every report field the flow's ASL reads, this handler (same revision) returns.
    read = set(re.findall(r"\$\.preflight\.report\.(\w+)",
                          (flow.TAG_POLICY_FILE.parents[1] / "templates/hookup-flow.yaml").read_text()))
    assert "stack_tags" in read and read <= set(result)


@pytest.mark.parametrize(("registry", "records", "reason"), [
    (FakeRegistry(status="PENDING_APPROVAL"), None, f"record not approved for {ARTIFACT}"),
    (FakeRegistry(customMetadata={"artifact_digest": "sha256:" + "c" * 64}), None, "artifact differs from approved"),
    (FakeRegistry(recordVersion="2"), None, "differs from the approved name or version"),
    (FakeRegistry(error=RuntimeError("throttled")), None, f"registry unreachable for {ARTIFACT}: RuntimeError"),
    (FakeRegistry(), {}, f"no registry record for {ARTIFACT}"),
    # The package digest is not the approval: every record carries the kit digest (hookup_kit contract).
    (FakeRegistry(digest="sha256:" + "b" * 64), None, "artifact differs from approved"),
    (FakeRegistry(), {ARTIFACT: RECORD_REF, "probe.Other": RECORD_REF}, "probe.Other is not an Execution artifact"),
])
def test_only_an_approved_registry_record_of_the_deployed_digest_passes_preflight(table, registry, records, reason):
    the_bundle = bundle()
    the_kit = kit(the_bundle)
    objects = preflight_objects(the_kit, the_bundle)
    approved = FakeRegistry()
    hookup_lambda.dispatch(preflight_event(the_kit), lambda_deps(table, objects, registry=approved))
    assert approved.calls == [(STAGE_REGISTRY_ID, "rec000000001")]  # that stage's registry, that record
    extra = {} if records is None else {"registry_record_ids": records}
    with pytest.raises(flow.PreflightFailed, match=f"{flow.REGISTRY_RULE}: .*{re.escape(reason)}"):
        hookup_lambda.dispatch(preflight_event(the_kit, extra), lambda_deps(table, objects, registry=registry))


def test_each_stage_registry_is_mapped_by_its_own_stage_tag():
    from agentic_harness.control_plane.registry.providers.aws.control import stage_registries

    arn = STAGE_REGISTRY
    assert stage_registries(arn, lambda _: {"aigp:stage": "dev"}) == {"dev": "devregistry01"}
    for text, tags in ((arn, {}), (f"{arn},{arn}", {"aigp:stage": "dev"}), ("arn:aws:iam::1:role/x", {"aigp:stage": "dev"})):
        with pytest.raises(ValueError, match="one per stage"):
            stage_registries(text, lambda _: tags)


def test_the_stage_stack_carries_the_tag_policy_tags_from_the_run_and_refuses_without_an_environment(table):
    the_bundle = bundle()
    the_kit = kit(the_bundle)
    deps = lambda_deps(table, preflight_objects(the_kit, the_bundle))
    tags = {item["Key"]: item["Value"] for item in hookup_lambda.dispatch(preflight_event(the_kit), deps)["stack_tags"]}
    policy = json.loads(flow.TAG_POLICY_FILE.read_text(encoding="utf-8"))
    assert set(tags) == {*policy["required_tags"], *policy["kit"]["required_tags"]}
    assert (tags["aigp:environment"], tags["aigp:stage"], tags["aigp:use-case-ref"]) == ("np", "dev", the_kit.use_case_ref)
    assert tags["aigp:capability"] == policy["kit"]["capability"]
    with pytest.raises(flow.PreflightFailed, match="AigpEnvironment"):
        hookup_lambda.dispatch(preflight_event(the_kit, {"parameters": {"DataKey": DATA_KEY, "ResourcePrefix": "probe"}}), deps)
    flow_template = (flow.TAG_POLICY_FILE.parents[1] / "templates/hookup-flow.yaml").read_text()
    assert '"InputPath": "$.preflight.report.stack_tags"' in flow_template  # set at CREATE only


def test_the_preflight_refuses_a_stage_without_its_own_service_role(table):
    the_bundle = bundle()
    the_kit = kit(the_bundle)
    deps = lambda_deps(table, preflight_objects(the_kit, the_bundle),  # another stage's role is never passed for dev
                       stage_roles={("use-case:probe", "test"): KEYED_ROLES[("use-case:probe", "test")]})
    with pytest.raises(flow.PreflightFailed, match="no stage service role for use-case:probe dev"):
        hookup_lambda.dispatch(preflight_event(the_kit), deps)


def test_a_second_use_case_never_deploys_with_another_use_cases_stage_role_s3(table):
    the_bundle = bundle()
    the_kit = kit(the_bundle)
    other = hookup_lambda.StageRole(arn=STAGE_ROLES["dev"], resource_prefix="probe")
    deps = lambda_deps(table, preflight_objects(the_kit, the_bundle), stage_roles={("use-case:other", "dev"): other})
    with pytest.raises(flow.PreflightFailed, match="no stage service role for use-case:probe dev"):
        hookup_lambda.dispatch(preflight_event(the_kit), deps)
    deps = lambda_deps(table, preflight_objects(the_kit, the_bundle))  # its own role, but a kit of another prefix
    with pytest.raises(flow.PreflightFailed, match="ResourcePrefix 'other' is not the stage role's"):
        hookup_lambda.dispatch(preflight_event(the_kit, {"parameters": {
            "DataKey": DATA_KEY, "AigpEnvironment": "np", "ResourcePrefix": "other"}}), deps)


def test_stage_service_roles_map_each_role_to_its_use_case_and_stage_and_refuse_anything_else():
    tags = {arn: {"aigp:use-case-ref": "use-case:probe", "aigp:resource-prefix": PREFIXES[stage]}
            for stage, arn in STAGE_ROLES.items()}
    second = "arn:aws:iam::111122223333:role/aigp-np-stage-sample2-dev-StageServiceRole-X"
    tags[second] = {"aigp:use-case-ref": "use-case:sample2", "aigp:resource-prefix": "sample2"}
    text = " , ".join([*STAGE_ROLES.values(), second])
    assert hookup_lambda.stage_service_roles(text, tags.get) == {
        **KEYED_ROLES, ("use-case:sample2", "dev"): hookup_lambda.StageRole(arn=second, resource_prefix="sample2")}
    for bad in (STAGE_ROLES["dev"] + "," + STAGE_ROLES["dev"].replace("ABCDEV", "OTHER"),  # two roles, one use case
                "arn:aws:iam::111122223333:role/probe-cfn",  # not a Control stage service role
                "arn:aws:iam::111122223333:role/aigp-np-stage-Dev-StageServiceRole-X"):
        with pytest.raises(ValueError):
            hookup_lambda.stage_service_roles(bad, lambda arn: tags.get(arn, tags[STAGE_ROLES["dev"]]))
    with pytest.raises(ValueError, match="aigp:use-case-ref"):  # an untagged role keys no use case
        hookup_lambda.stage_service_roles(STAGE_ROLES["dev"], lambda _arn: {})


def test_a_new_use_cases_stage_roles_come_from_its_record_and_an_unreadable_record_passes_none():
    """T8.5: a new record's roles apply with no np-hookup deploy; a role tagged for another use case is refused, and
    with no good read for 120 s no role is passed (fail closed)."""
    from aigp_console_api.use_case_registry import RecordReader, UseCaseRecord

    second = "arn:aws:iam::111122223333:role/aigp-np-stage-sample2-dev-StageServiceRole-X"
    tags = {second: {"aigp:use-case-ref": "use-case:sample2", "aigp:resource-prefix": "sample2"}}

    def record(use_case_ref, roles):
        name = use_case_ref.removeprefix("use-case:")
        return UseCaseRecord.model_validate({
            "use_case": {"id": name, "use_case_ref": use_case_ref, "application_ref": f"application:{name}",
                         "display_name": name, "try_agent_target": "kit:dev/RuntimeTarget.Name", "generator": "g",
                         "kit": {"repository": "https://github.com/example-org/s2.git", "commit": "1" * 40,
                                 "path": "kit"}},
            "environments": ["np"], "grants": {}, "stage_service_role_arns": roles, "reason": "onboard", "version": 1,
            "status": "approved", "prepared_by": "a", "prepared_at": "2026-12-07T00:00:00Z", "approved_by": "b"})

    class Table:
        records, ok = [], True

        def values(self):
            if not self.ok:
                raise RuntimeError("DynamoDB unreachable")
            return self.records

    table, now = Table(), [0.0]
    roles = hookup_lambda.RecordStageRoles(RecordReader(type("State", (), {"use_cases": table})(),
                                                        clock=lambda: now[0]), tags.get)
    assert roles.get(("use-case:sample2", "dev")) is None
    table.records, now[0] = [record("use-case:sample2", [second])], 45.0
    assert roles[("use-case:sample2", "dev")] == hookup_lambda.StageRole(arn=second, resource_prefix="sample2")
    table.records, now[0] = [record("use-case:probe", [second])], 90.0  # another use case's role
    with pytest.raises(ValueError, match="tagged for another use case"):
        roles.get(("use-case:probe", "dev"))
    table.records, now[0] = [record("use-case:sample2", [second])], 135.0
    assert roles.get(("use-case:sample2", "dev")) is not None
    table.ok, now[0] = False, 256.0
    assert roles.get(("use-case:sample2", "dev")) is None


def _test_call_records(roles, *, ok=True):
    """A RecordReader over one approved probe record with these stage role ARNs (or an unreachable table)."""
    from aigp_console_api.use_case_registry import RecordReader, UseCaseRecord

    record = UseCaseRecord.model_validate({
        "use_case": {"id": "probe", "use_case_ref": "use-case:probe", "application_ref": "application:probe",
                     "display_name": "probe", "try_agent_target": "kit:dev/RuntimeTarget.Name", "generator": "g",
                     "kit": {"repository": "https://github.com/example-org/p.git", "commit": "1" * 40, "path": "kit"}},
        "environments": ["np"], "grants": {}, "stage_service_role_arns": roles, "reason": "onboard", "version": 3,
        "status": "approved", "prepared_by": "a", "prepared_at": "2026-12-07T00:00:00Z", "approved_by": "b"})

    class Table:
        def values(self):
            if not ok:
                raise RuntimeError("DynamoDB unreachable")
            return [record]

    return RecordReader(type("State", (), {"use_cases": Table()})())


def _stage_role(stage):
    return f"arn:aws:iam::111122223333:role/aigp-np-stage-{stage}-StageServiceRole-X"


def test_the_test_call_finds_each_record_stages_stack_by_the_flows_naming_rule():
    """T8.1: no StageStacksJson; the stack is hookup_lambda.stack_name of a stage the record has, and only a
    complete one passes."""
    records = _test_call_records([_stage_role(stage) for stage in ("dev", "test", "prod")])
    event = {"use_case_ref": "use-case:probe", "stage": "test", "kit_digest": "sha256:" + "0" * 64}
    seen = []

    def describe(status):
        return lambda StackName: seen.append(StackName) or {"Stacks": [{"StackStatus": status}]}  # noqa: N803

    result = hookup_lambda.test_call(event, records, describe("UPDATE_COMPLETE"))
    assert seen == [hookup_lambda.stack_name("use-case:probe", "test", 1)] and result["record_version"] == 3
    with pytest.raises(ValueError, match="UPDATE_ROLLBACK_COMPLETE"):
        hookup_lambda.test_call(event, records, describe("UPDATE_ROLLBACK_COMPLETE"))


@pytest.mark.parametrize("roles, ok, use_case_ref", [
    ([_stage_role("dev")], True, "use-case:probe"),  # the record has no test stage
    ([_stage_role("test")], True, "use-case:other"),  # no record for this use case
    ([_stage_role("test")], False, "use-case:probe"),  # no good registry read: the reader holds none
])
def test_the_test_call_refuses_a_stage_no_readable_approved_record_has(roles, ok, use_case_ref):
    def describe(**_):
        raise AssertionError("refused before any stack read")

    with pytest.raises(ValueError, match=f"no approved use-case record gives {use_case_ref} a stage test"):
        hookup_lambda.test_call({"use_case_ref": use_case_ref, "stage": "test"}, _test_call_records(roles, ok=ok),
                                describe)


@pytest.mark.parametrize("live, reason", [
    (b"", "no live deploy preflight is pinned"),
    ("failing", "does not cover this run (passed) [denied] s3vectors:ListTagsForResource is implicitDeny"),
    ("other", "does not cover this run (kit)"),
    ("test-stage", "does not cover this run (stack, role)"),  # a test preflight reused for dev (or dev for test)
])
def test_a_missing_failing_or_other_kit_live_preflight_refuses_the_run(table, live, reason):
    the_bundle = bundle()
    the_kit = kit(the_bundle)
    record = {"failing": live_record(the_kit, failures=[{"kind": "denied", "message":
                                                         "s3vectors:ListTagsForResource is implicitDeny"}]),
              "other": live_record(the_kit, kit_digest="sha256:" + "b" * 64),
              "test-stage": live_record(the_kit, stage="test")}.get(live, live)
    event = preflight_event(the_kit)
    if not record:
        del event["inputs"]["live_preflight"]
    deps = lambda_deps(table, preflight_objects(the_kit, the_bundle, record or None))
    with pytest.raises(flow.PreflightFailed, match=re.escape("hub:live_preflight: ") + ".*" + re.escape(reason)):
        hookup_lambda.dispatch(event, deps)
    assert deps.documents == {} and table._table.items == {}


def test_the_passing_live_preflight_is_bound_into_the_report_digest(table):
    the_bundle = bundle()
    the_kit = kit(the_bundle)
    result = hookup_lambda.dispatch(preflight_event(the_kit), lambda_deps(table, preflight_objects(the_kit, the_bundle)))
    assert {"rule_id": "hub:live_preflight", "source": "hub", "status": "met", "blocking": True,
            "reason": "sha256:" + "a" * 64} in result["results"]


def test_a_no_change_change_set_is_a_no_op_and_any_other_failed_reason_stays_a_failure(table):
    deps = lambda_deps(table)
    no_changes = {"Status": "FAILED", "StatusReason": "The submitted information didn't contain changes. "
                                                      "Submit different information to create a change set."}
    assert hookup_lambda.dispatch({"step": "change_set_failed", "change_set": no_changes}, deps) == {"no_changes": True}
    for change_set in ({"Status": "FAILED", "StatusReason": "Template format error: unresolved resource"},
                       {"Status": "FAILED", "StatusReason": "Error: The submitted information didn't contain changes."},
                       {"Status": "FAILED"}, {**no_changes, "Status": "CREATE_COMPLETE"}):
        with pytest.raises(hookup_lambda.ChangeSetFailed):
            hookup_lambda.dispatch({"step": "change_set_failed", "change_set": change_set}, deps)


def test_a_kit_that_creates_a_key_is_refused_server_side_even_when_its_own_guard_allowed_it(table, tmp_path):
    # The kit repository's old copy of the guard allowed a key the kit creates; AIGP's refuses it (stages_create_no_key).
    weaker = tmp_path / "use-case-dedicated-services.guard"
    weaker.write_text(flow.KIT_GUARD_FILE.read_text().replace("    %keys empty\n", ""))
    keyed = {**TEMPLATE, "Resources": {**TEMPLATE["Resources"], "OwnKey": {"Type": "AWS::KMS::Key", "Properties": {}}}}
    from agentic_harness_delivery.deployment.hookup_kit import CfnLintGuardChecker

    files = artifacts(keyed, guard_rules=CfnLintGuardChecker((weaker,)).rules)  # what that generator recorded
    the_bundle = bundle()
    the_kit = kit(the_bundle, files)
    objects = {**preflight_objects(the_kit, the_bundle), **files, "kit": sign(kit_bytes(the_kit))}
    with pytest.raises(flow.PreflightFailed, match=r"hub:guard_rules: the kit was checked with guard rules .*not AIGP's"):
        hookup_lambda.dispatch(preflight_event(the_kit), lambda_deps(table, objects))
    assert table._table.items == {}


@pytest.mark.parametrize("recorded", [None, {}, {"use-case-dedicated-services.guard": "sha256:" + "0" * 64},
                                      {**flow.kit_guard_rules(), "extra.guard": "sha256:" + "1" * 64}])
def test_only_aigps_own_kit_guard_is_accepted(recorded, tmp_path):
    assert flow.guard_rules_result(flow.kit_guard_rules()).status is RuleStatus.MET
    assert flow.guard_rules_result(recorded).status is RuleStatus.MISSING
    assert flow.guard_rules_result(flow.kit_guard_rules(), tmp_path / "absent.guard").status is RuleStatus.UNKNOWN


def test_a_failed_preflight_names_each_check_and_stops_before_any_write(table):
    the_bundle = bundle()
    the_kit = kit(the_bundle)
    deps = lambda_deps(table, preflight_objects(the_kit, the_bundle))
    event = preflight_event(the_kit, {"parameters": {"DataKey": "arn:aws:kms:us-west-2:1:key/x", "ResourcePrefix": "probe"}})
    with pytest.raises(flow.PreflightFailed, match="hub:key:Data: Data uses"):
        hookup_lambda.dispatch(event, deps)
    assert deps.documents == {} and table._table.items == {}


def test_the_lambda_lease_approval_and_read_back_steps_run_end_to_end(table):
    deps = lambda_deps(table)
    base = {**IDS, "release_seq": 2, "attempt_seq": 1, "account_id": "111122223333"}
    assert hookup_lambda.dispatch({**base, "step": "lease"}, deps) == hookup_lambda.dispatch({**base, "step": "lease"}, deps)
    with pytest.raises(flow.ApprovalMissing):  # read back writes, so it reads the approval itself first
        hookup_lambda.dispatch({**base, "step": "read_back", "stack": {}}, deps)
    approve(table)
    assert hookup_lambda.dispatch({**base, "step": "approval"}, deps)["approval_seq"] == 1
    result = hookup_lambda.dispatch({**base, "step": "read_back", "expected_fact_digests": EXPECTED,
                                     "stack": {"Stacks": [{"Outputs": [{"OutputKey": "DataKey", "OutputValue": DATA_KEY}]}]}}, deps)
    assert result["binding_state"] == "verified"
    token = hookup_lambda.dispatch({**base, "step": "lease"}, deps)["owner_token"]
    assert hookup_lambda.dispatch({**base, "step": "release", "owner_token": "another"}, deps) == {"released": False}
    assert any(key.startswith("stage-lease:") for key in deps.documents)  # another attempt's lease stays
    assert hookup_lambda.dispatch({**base, "step": "release", "owner_token": token}, deps) == {"released": True}
    assert not any(key.startswith("stage-lease:") for key in deps.documents)
    with pytest.raises(ValueError, match="unknown"):
        hookup_lambda.dispatch({"step": "skip"}, deps)


@shaped("bedrock-agentcore-control")
class FakeRateLimits:
    """In-memory bedrock-agentcore-control rate limits; ``drift`` makes the read back differ."""

    def __init__(self, existing=None, drift=False):
        self.limits, self.calls, self.drift = dict(existing or {}), [], drift

    def can_paginate(self, _operation):
        """Report no paginator."""
        return False

    def list_gateway_rate_limits(self, *, gatewayIdentifier, **_page):
        """List the gateway's rate limits."""
        return {"rateLimits": list(self.limits.values())}

    def _put(self, name, request):
        self.calls.append(name)
        current = self.limits.get(request["rateLimitId"], {})
        self.limits[request["rateLimitId"]] = {**current, **request, "status": "ACTIVE"}
        return self.limits[request["rateLimitId"]]

    def create_gateway_rate_limit(self, *, gatewayIdentifier, **request):
        """Create a rate limit."""
        return self._put("create", request)

    def update_gateway_rate_limit(self, *, gatewayIdentifier, **request):
        """Update a rate limit."""
        return self._put("update", request)

    def get_gateway_rate_limit(self, *, gatewayIdentifier, rateLimitId):
        """Return a rate limit."""
        live = dict(self.limits[rateLimitId])
        if self.drift:
            live["entries"] = []
        return live

    def batch_put_gateway_rate_limits(self, **_):
        """Fail: BatchPut replaces every limit on the shared gateway."""
        raise AssertionError("BatchPut replaces every limit on the shared Gateway")


def rate_limits_json(*ids):
    """Rate limit declarations by target name for the given IDs."""
    return json.dumps([{"rate_limit_id": rate_id, "dimension_keys": ["targetName"],
                        "entries": [{"dimensions": {"targetName": "model"}, "requests": {"rate": 60}}]}
                       for rate_id in ids]).encode()


def rate_limit_event(**inputs):
    """A rate_limits step event with the given inputs."""
    return {**IDS, "step": "rate_limits", "inputs": inputs}


def rate_limit_deps(table, gateway, payload):
    """Lambda dependencies whose gateway client is the given fake."""
    deps = lambda_deps(table, {"limits": payload})
    deps.gateway, deps.gateway_id = gateway, "aigp-np-gw"
    return deps


PIN = {"bucket": "kits", "key": "limits", "version_id": "v1", "sha256": "0" * 64}


def test_the_rate_limit_step_converges_owned_limits_and_reads_them_back(table):
    owned = hookup_lambda.rate_limit_owner_prefix(IDS["use_case_ref"]) + "lob-requests"
    other = {"rateLimitId": "another-spoke.x", "dimensionKeys": ["toolName"], "entries": [], "status": "ACTIVE"}
    gateway = FakeRateLimits({"another-spoke.x": other})
    deps = rate_limit_deps(table, gateway, rate_limits_json(owned))
    with pytest.raises(flow.ApprovalMissing):  # it writes Gateway rate limits, so it reads the approval itself first
        hookup_lambda.dispatch(rate_limit_event(rate_limits=PIN), deps)
    assert gateway.calls == []
    approve(table)
    assert hookup_lambda.dispatch(rate_limit_event(rate_limits=PIN), deps) == {
        "rate_limits": [f"gateway-rate-limit:{owned}@v1"]}
    hookup_lambda.dispatch(rate_limit_event(rate_limits=PIN), deps)  # a redrive with equal entries writes nothing
    assert gateway.calls == ["create"] and gateway.limits["another-spoke.x"] == other
    assert hookup_lambda.dispatch(rate_limit_event(), deps) == {"rate_limits": []}


def test_the_rate_limit_step_refuses_foreign_ids_and_a_read_back_that_differs(table):
    approve(table)
    gateway = FakeRateLimits()
    with pytest.raises(flow.PreflightFailed, match="another-spoke.x"):
        hookup_lambda.dispatch(rate_limit_event(rate_limits=PIN),
                               rate_limit_deps(table, gateway, rate_limits_json("another-spoke.x")))
    assert gateway.calls == []  # nothing written
    owned = hookup_lambda.rate_limit_owner_prefix(IDS["use_case_ref"]) + "lob"
    with pytest.raises(hookup_lambda.RateLimitReadBackFailed):
        hookup_lambda.dispatch(rate_limit_event(rate_limits=PIN),
                               rate_limit_deps(table, FakeRateLimits(drift=True), rate_limits_json(owned)))


def client_limits_json(rate_id, client):
    """A per-client rate limit declaration."""
    return json.dumps([{"rate_limit_id": rate_id, "dimension_keys": ["$.context.jwt.client_id"],
                        "entries": [{"dimensions": {"$.context.jwt.client_id": client}, "requests": {"rate": 60}}]}]).encode()


def test_two_use_cases_on_the_same_dimension_keys_share_one_limit_and_keep_both_entries(table):
    """T10.7: the hook-up step owns entries, not IDs, so use case 2 on [client_id] merges instead of a 409."""
    approve(table)
    gateway = FakeRateLimits()
    hookup_lambda.dispatch(rate_limit_event(rate_limits=PIN), rate_limit_deps(
        table, gateway, client_limits_json(hookup_lambda.rate_limit_owner_prefix(IDS["use_case_ref"]) + "lob", "probe-client")))
    other = {**IDS, "use_case_ref": "use-case:uc2"}
    approve(table, use_case_ref="use-case:uc2")
    hookup_lambda.dispatch({**other, "step": "rate_limits", "inputs": {"rate_limits": PIN}}, rate_limit_deps(
        table, gateway, client_limits_json(hookup_lambda.rate_limit_owner_prefix("use-case:uc2") + "lob", "uc2-client")))
    (limit,) = gateway.limits.values()
    assert gateway.calls == ["create", "update"]
    assert {entry["dimensions"]["$.context.jwt.client_id"] for entry in limit["entries"]} == {"probe-client", "uc2-client"}


class Records:
    """Fake use-case record reader."""
    def __init__(self, *records):
        self.items = records

    def records(self):
        """Return the records."""
        return self.items


def use_case_record(use_case_id, rpm, *, client_from_ssm="aigp-np-identity/AgentClientId"):
    """A use-case record with a request-per-minute limit."""
    from aigp_console_api.use_case_registry import UseCaseRecord
    return UseCaseRecord.model_validate({
        "use_case": {"id": use_case_id, "use_case_ref": f"use-case:{use_case_id}",
                     "application_ref": f"application:{use_case_id}", "display_name": use_case_id,
                     "try_agent_target": "kit:dev/RuntimeTarget.Name", "generator": "aigp-probe-kit-v1",
                     "gateway_requests_per_minute": rpm, "gateway_client_from_ssm": client_from_ssm,
                     "kit": {"repository": "https://example.com/kit.git", "commit": "a" * 40, "path": "kit"}},
        "environments": ["np"], "grants": {}, "version": 2, "status": "approved", "reason": "rpm",
        "prepared_by": "admin-a", "prepared_at": T0, "approved_by": "admin-b", "approved_at": T0})


def record_deps(gateway, *records, documents=None):
    """Lambda dependencies with use-case records and SSM client IDs."""
    clients = {"aigp-np-identity/AgentClientId": "probe-client", "aigp-np-uc2/AgentClientId": "uc2-client"}
    deps = lambda_deps(flow.ApprovalTable(FakeTable()))
    deps.gateway, deps.gateway_id, deps.use_cases, deps.parameter = gateway, "aigp-np-gw", Records(*records), clients.__getitem__
    deps.documents = {} if documents is None else documents
    return deps


def test_a_record_change_of_rpm_updates_its_one_entry_with_no_stack_step():
    """T10.7 GWT: probe's record at 600, an Admin sets 300: the shared limit's probe entry reads 300 after one run;
    uc2's entry stays, and the foundation's limit (found by its keys) is adopted, never a second one created."""
    probe = {"dimensions": {"$.context.jwt.client_id": "probe-client", "targetName": "*"},
             "requests": [{"rate": 600.0, "period": "minute"}]}
    uc2 = {"dimensions": {"$.context.jwt.client_id": "uc2-client", "targetName": "*"},
           "requests": [{"rate": 100, "period": "minute"}]}
    gateway = FakeRateLimits({"aigp-np-gw-use-cases": {
        "rateLimitId": "aigp-np-gw-use-cases", "dimensionKeys": ["$.context.jwt.client_id", "targetName"],
        "entries": [probe, uc2], "status": "ACTIVE"}})
    deps = record_deps(gateway, use_case_record("probe", 600))
    unchanged = hookup_lambda.step_use_case_rate_limit({"use_case_id": "probe"}, deps)
    assert gateway.calls == [] and unchanged["status"] == "ACTIVE"  # 600 == 600.0: nothing to write
    deps.use_cases = Records(use_case_record("probe", 300))
    receipt = hookup_lambda.step_use_case_rate_limit({"use_case_id": "probe"}, deps)
    assert gateway.calls == ["update"] and list(gateway.limits) == ["aigp-np-gw-use-cases"]
    assert receipt["before"] == [probe, uc2] and receipt["approved_by"] == "admin-b" and receipt["record_version"] == 2
    assert {entry["dimensions"]["$.context.jwt.client_id"]: entry["requests"][0]["rate"]
            for entry in gateway.limits["aigp-np-gw-use-cases"]["entries"]} == {"probe-client": 300, "uc2-client": 100}
    assert deps.documents == {}  # the lease is released


def test_two_concurrent_record_writers_keep_both_entries():
    """The lease lets one writer merge at a time; the second is refused, retries, and both entries are kept."""
    gateway, documents = FakeRateLimits(), {}
    first = record_deps(gateway, use_case_record("probe", 600), documents=documents)
    second = record_deps(gateway, use_case_record("uc2", 100, client_from_ssm="aigp-np-uc2/AgentClientId"),
                         documents=documents)
    hookup_lambda._limit_lease(first, "gateway-rate-limit-lease:$.context.jwt.client_id,targetName", "use-case:probe")
    with pytest.raises(leases.LeaseRefused):
        hookup_lambda.step_use_case_rate_limit({"use_case_id": "uc2"}, second)
    assert gateway.calls == []
    documents.clear()
    hookup_lambda.step_use_case_rate_limit({"use_case_id": "probe"}, first)
    hookup_lambda.step_use_case_rate_limit({"use_case_id": "uc2"}, second)
    (limit,) = gateway.limits.values()
    assert limit["rateLimitId"] == hookup_lambda.USE_CASE_RATE_LIMIT_ID and gateway.calls == ["create", "update"]
    assert {entry["dimensions"]["$.context.jwt.client_id"] for entry in limit["entries"]} == {"probe-client", "uc2-client"}


def test_the_record_step_reads_only_approved_records_removes_an_entry_and_refuses_the_last_removal():
    gateway = FakeRateLimits()
    with pytest.raises(flow.PreflightFailed, match="no approved use-case record"):
        hookup_lambda.step_use_case_rate_limit({"use_case_id": "uc9"}, record_deps(gateway, use_case_record("probe", 600)))
    uc2 = use_case_record("uc2", 100, client_from_ssm="aigp-np-uc2/AgentClientId")
    deps = record_deps(gateway, use_case_record("probe", 600), uc2)
    hookup_lambda.step_use_case_rate_limit({"use_case_id": "probe"}, deps)
    hookup_lambda.step_use_case_rate_limit({"use_case_id": "uc2"}, deps)
    deps.use_cases = Records(use_case_record("probe", None), uc2)  # the record keeps its client, drops its rate
    hookup_lambda.step_use_case_rate_limit({"use_case_id": "probe"}, deps)
    (limit,) = gateway.limits.values()
    assert [entry["dimensions"]["$.context.jwt.client_id"] for entry in limit["entries"]] == ["uc2-client"]
    deps.use_cases = Records(use_case_record("uc2", None, client_from_ssm="aigp-np-uc2/AgentClientId"))
    with pytest.raises(flow.PreflightFailed, match="last entry"):  # no flow holds DeleteGatewayRateLimit
        hookup_lambda.step_use_case_rate_limit({"use_case_id": "uc2"}, deps)
    assert gateway.calls == ["create", "update", "update"] and deps.documents == {}


def test_the_flow_finishes_on_its_own_role_after_the_approver_token_expired(table):
    """Only the approval item and the injected clock decide; no human token is read by any step."""
    approve(table)
    deps = lambda_deps(table, clock=FixedClock(T0 + timedelta(hours=3)))
    assert hookup_lambda.dispatch({**IDS, "step": "approval", "authorization": "expired-token"}, deps)


# --- routes ------------------------------------------------------------------------------------------

MACHINE = "arn:aws:states:us-west-2:111122223333:stateMachine:aigp-hookup"


@shaped("stepfunctions")
class FakeStepFunctions:
    """Fake Step Functions client: starts, describes and resumes executions."""
    class exceptions:
        """The Step Functions exceptions the routes catch."""
        class ExecutionAlreadyExists(Exception):
            """Step Functions duplicate execution name error."""
            pass

    def __init__(self, lose_response=False):
        self.executions, self.resumed, self.lose_response = {}, [], lose_response

    def start_execution(self, *, stateMachineArn, name, input):
        """Start a running execution; raise ExecutionAlreadyExists for a reused name."""
        arn = stateMachineArn.replace(":stateMachine:", ":execution:") + f":{name}"
        if name in self.executions:
            raise self.exceptions.ExecutionAlreadyExists()
        self.executions[name] = {"input": input, "status": "RUNNING"}
        if self.lose_response:
            self.lose_response = False
            raise TimeoutError("lost response")
        return {"executionArn": arn}

    def describe_execution(self, *, executionArn):
        """Return the execution."""
        return self.executions[executionArn.rsplit(":", 1)[1]]

    def send_task_success(self, *, taskToken, output):
        """Record the resumed task token and output."""
        self.resumed.append((taskToken, output))


def principal(subject, actions=("execute:prepare", "execute:approve", "execute:read")):
    """A human principal with hook-up actions."""
    return ConsolePrincipal(identity=PrincipalIdentity(principal_type=PrincipalType.HUMAN, subject_key=subject,
                                                       identity_provider="local"),
                            actions=frozenset(actions), scope_refs=frozenset({"application:reference"}))


@pytest.fixture
def wired():
    sfn, clock = FakeStepFunctions(), {"now": FixedClock(T0)}
    table = flow.ApprovalTable(FakeTable())

    class Clock:
        def now(self):
            return clock["now"].now()

    app = FastAPI()
    app.include_router(hookup_router(ConsoleState(), lambda *args: None, flow_port=HookupFlowPort(sfn, MACHINE),
                                     approvals=table, kit_keys=KEYS, verifiers=VERIFIERS, clock=Clock(), window_hours=4))
    actor = {"value": principal("actor:preparer")}
    app.dependency_overrides[resolve_principal] = lambda: actor["value"]
    return TestClient(app), sfn, table, actor, clock


def prepare(client, envelope=None, attempt=1):
    """Prepare a hook-up for a signed kit through the API."""
    envelope = envelope or sign(kit_bytes(kit()))
    return client.post("/v1/execute/hookups", json={
        "application_ref": "application:reference", "use_case_ref": "use-case:probe", "stage": "dev",
        "attempt_seq": attempt, "kit_envelope": base64.b64encode(envelope).decode(), "inputs": {}})


def test_prepare_approve_start_and_status(wired):
    client, sfn, _table, actor, _clock = wired
    created = prepare(client)
    assert created.status_code == 201, created.text
    ref = created.json()["hookup_ref"]
    assert created.json()["execution_name"] == "use-case-probe-dev-1"
    assert client.post(f"/v1/execute/hookups/{ref}/approve").status_code == 403  # the preparer may not approve
    actor["value"] = principal("actor:approver")
    approved = client.post(f"/v1/execute/hookups/{ref}/approve")
    assert approved.status_code == 200, approved.text
    assert approved.json()["execution_arn"].endswith(":execution:aigp-hookup:use-case-probe-dev-1")
    assert client.get(f"/v1/execute/hookups/{ref}").json()["status"] == "RUNNING"
    assert client.post(f"/v1/execute/hookups/{ref}/approve").status_code == 200  # retry: same execution
    assert len(sfn.executions) == 1


def test_a_preparer_may_not_self_approve_a_new_attempt_of_a_digest_someone_else_approved(wired):
    """Live C2 (2026-11-11): the in-window approval of attempt 1 must not start attempt 2 for its own preparer."""
    client, sfn, _table, actor, _clock = wired
    first = prepare(client).json()["hookup_ref"]
    actor["value"] = principal("actor:approver")
    assert client.post(f"/v1/execute/hookups/{first}/approve").status_code == 200
    second = prepare(client, attempt=2).json()["hookup_ref"]  # the approver now prepares attempt 2 alone
    refused = client.post(f"/v1/execute/hookups/{second}/approve")
    assert refused.status_code == 403 and "preparer" in refused.json()["detail"]
    assert client.post(f"/v1/execute/hookups/{second}/reapprove").status_code == 403
    assert len(sfn.executions) == 1
    actor["value"] = principal("actor:third")
    assert client.post(f"/v1/execute/hookups/{second}/approve").status_code == 200  # two people for attempt 2
    assert len(sfn.executions) == 2


def test_a_lost_start_response_is_retried_idempotently(wired):
    client, sfn, _table, actor, _clock = wired
    sfn.lose_response = True
    ref = prepare(client).json()["hookup_ref"]
    actor["value"] = principal("actor:approver")
    assert client.post(f"/v1/execute/hookups/{ref}/approve").status_code == 503
    assert client.post(f"/v1/execute/hookups/{ref}/approve").status_code == 200
    assert len(sfn.executions) == 1


def test_an_unsigned_kit_or_another_kit_on_the_same_attempt_is_refused(wired):
    client, *_ = wired
    assert prepare(client, envelope=sign(kit_bytes(kit()), key="arn:aws:kms:us-west-2:1:key/other")).status_code == 422
    assert prepare(client).status_code == 201
    assert prepare(client, envelope=sign(kit_bytes(kit(release_seq=3)))).status_code == 409


def test_reapproval_after_expiry_resumes_the_same_execution(wired):
    client, sfn, table, actor, clock = wired
    ref = prepare(client).json()["hookup_ref"]
    actor["value"] = principal("actor:approver")
    client.post(f"/v1/execute/hookups/{ref}/approve")
    the_kit = kit()
    clock["now"] = FixedClock(T0 + timedelta(hours=5))
    flow.park_for_reapproval(table, use_case_ref="use-case:probe", stage="dev", kit_digest=the_kit.digest,
                             task_token="token-1")
    actor["value"] = principal("actor:approver-2")
    resumed = client.post(f"/v1/execute/hookups/{ref}/reapprove")
    assert resumed.status_code == 200, resumed.text
    assert sfn.resumed[0][0] == "token-1" and len(sfn.executions) == 1
    stored = table.get("use-case:probe", "dev", the_kit.digest)
    assert stored.task_token is None  # cleared only after SendTaskSuccess succeeded


def test_a_failed_send_task_success_keeps_the_token(wired):
    client, sfn, table, actor, clock = wired
    ref = prepare(client).json()["hookup_ref"]
    actor["value"] = principal("actor:approver")
    client.post(f"/v1/execute/hookups/{ref}/approve")
    the_kit = kit()
    clock["now"] = FixedClock(T0 + timedelta(hours=5))
    flow.park_for_reapproval(table, use_case_ref="use-case:probe", stage="dev", kit_digest=the_kit.digest,
                             task_token="token-1")
    refusal = ClientError({"Error": {"Code": "ThrottlingException", "Message": "Rate exceeded"},
                           "ResponseMetadata": {"HTTPStatusCode": 400, "RequestId": "req-1"}}, "SendTaskSuccess")

    def failing(*, taskToken, output):
        raise refusal

    sfn.send_task_success = failing
    actor["value"] = principal("actor:approver-2")
    failed = client.post(f"/v1/execute/hookups/{ref}/reapprove")
    assert failed.status_code == 400
    assert failed.json()["detail"] == {"aws_error_code": "ThrottlingException", "message": "Rate exceeded",
                                       "request_id": "req-1"}
    assert table.get("use-case:probe", "dev", the_kit.digest).task_token == "token-1"
    del sfn.send_task_success  # the retry resumes with the same stored token, then clears it
    assert client.post(f"/v1/execute/hookups/{ref}/reapprove").status_code == 200
    assert sfn.resumed == [("token-1", sfn.resumed[0][1])]
    assert table.get("use-case:probe", "dev", the_kit.digest).task_token is None


def test_unconfigured_routes_fail_closed():
    app = FastAPI()
    app.include_router(hookup_router(ConsoleState(), lambda *args: None, flow_port=None, approvals=None))
    app.dependency_overrides[resolve_principal] = lambda: principal("actor:preparer")
    assert prepare(TestClient(app)).status_code == 503


# --- stages and promotion (plan WP EXE-4, gaps 55 and 8; D2, D8) ---------------------------------

from aigp_console_api.onboarding import promotion  # noqa: E402

TEST_ARN = "arn:aws:states:us-west-2:111122223333:execution:aigp-hookup:use-case-probe-test-1"


FLOW_OUTPUT = json.dumps(load("hookup-flow-output"))  # generated from the flow's real output path (DR30)


def evidence(stage="test", digest=DIGEST, arn=TEST_ARN, output=FLOW_OUTPUT):
    """Stage evidence of a succeeded hook-up flow."""
    return promotion.stage_evidence(stage=stage, kit_digest=digest, execution_arn=arn, status="SUCCEEDED", output=output)


def test_promotion_without_evidence_from_the_stage_before_is_refused():
    stages = ("dev", "test", "prod")
    assert promotion.require_promotion(stages=stages, stage="dev", kit_digest=DIGEST, latest_previous=None) is None
    with pytest.raises(promotion.PromotionRefused, match="needs a succeeded test run"):
        promotion.require_promotion(stages=stages, stage="prod", kit_digest=DIGEST, latest_previous=None)
    assert promotion.stage_evidence(stage="test", kit_digest=DIGEST, execution_arn=TEST_ARN, status="FAILED",
                                    output="{}") is None
    assert evidence(output="{}") is None  # a success without a facts receipt is no evidence
    with pytest.raises(promotion.PromotionRefused, match="needs a succeeded test run"):  # dev evidence cannot skip test
        promotion.require_promotion(stages=stages, stage="prod", kit_digest=DIGEST, latest_previous=evidence("dev"))


def test_every_stage_runs_the_same_kit_digest():
    with pytest.raises(promotion.PromotionRefused, match="another kit digest"):
        promotion.require_promotion(stages=("dev", "test", "prod"), stage="prod", kit_digest=DIGEST,
                                    latest_previous=evidence(digest="sha256:" + "e" * 64))


def test_a_promotion_bound_to_one_test_run_is_refused_after_the_test_stage_re_runs():  # D2
    rerun = evidence(arn=TEST_ARN.replace("-1", "-2"))
    with pytest.raises(promotion.PromotionRefused, match="re-ran"):
        promotion.require_promotion(stages=("dev", "test", "prod"), stage="prod", kit_digest=DIGEST,
                                    latest_previous=rerun, bound=evidence())


def test_a_release_that_skips_a_resolved_cd_stage_is_refused():
    assert "hub:cd_stages" in failed(run_preflight(stages=("dev", "prod")))
    assert "hub:cd_stages" in failed(run_preflight(stages=("dev", "prod", "test")))
    assert "hub:cd_stages" not in failed(run_preflight(stages=("dev", "test", "staging", "prod")))  # a spoke adds one


def test_a_new_approval_replaces_one_bound_to_an_earlier_run_of_the_stage_before(table):
    first = approve(table, stage="prod", promoted_from=evidence())
    assert approve(table, stage="prod", promoted_from=evidence()) == first  # retry: the same approval
    fresh = approve(table, stage="prod", promoted_from=evidence(arn=TEST_ARN.replace("-1", "-2")))
    assert fresh.approval_seq == first.approval_seq + 1 and fresh.promoted_from.execution_arn.endswith("-2")


def test_a_newer_bundle_mid_release_keeps_the_approved_version_unless_it_refuses_the_kit(table):  # D8
    the_bundle = bundle()
    the_kit = kit(the_bundle)
    extra = {"current_bundle": {"bucket": "kits", "key": "bundle-new", "version_id": "v1", "sha256": "0" * 64},
             "current_hub_catalog": {"bucket": "kits", "key": "hub-new", "version_id": "v1", "sha256": "0" * 64}}

    def run(new_bundle):
        objects = {**preflight_objects(the_kit, the_bundle), "bundle-new": new_bundle.model_dump_json().encode(),
                   "hub-new": hub(new_bundle).model_dump_json().encode()}
        return hookup_lambda.dispatch(preflight_event(the_kit, extra), lambda_deps(table, objects))

    assert run(bundle(version=4))["report_digest"]  # only the pin differs: deploys on version 3
    with pytest.raises(flow.PreflightFailed, match="bundle version 4 refuses this kit: hub:key:Data"):
        run(bundle(version=4, keys_storage=KeysStorageRules(kms_key_arns=(BUNDLE_KEY,))))


def prepare_stage(client, stage, attempt=1, inputs=None):
    """Prepare a hook-up for a stage through the API."""
    return client.post("/v1/execute/hookups", json={
        "application_ref": "application:reference", "use_case_ref": "use-case:probe", "stage": stage,
        "attempt_seq": attempt, "kit_envelope": base64.b64encode(sign(kit_bytes(kit()))).decode(),
        "inputs": {"bundle": "pin-3"} if inputs is None else inputs})


def run_stage(client, sfn, actor, stage, attempt=1, approver="actor:approver"):
    """Prepare, approve and finish a stage's hook-up."""
    actor["value"] = principal("actor:preparer")
    created = prepare_stage(client, stage, attempt)
    assert created.status_code == 201, created.text
    actor["value"] = principal(approver)
    approved = client.post(f"/v1/execute/hookups/{created.json()['hookup_ref']}/approve")
    assert approved.status_code == 200, approved.text
    name = approved.json()["execution_name"]
    sfn.executions[name].update(status="SUCCEEDED", output=json.dumps({**load("hookup-flow-output"), "run": name}))
    return approved.json()["execution_arn"]


def test_the_probe_kit_runs_dev_test_prod_with_one_digest_and_a_distinct_prod_approver(wired):
    client, sfn, table, actor, _clock = wired
    assert prepare_stage(client, "test").status_code == 409  # no dev run yet
    arns = [run_stage(client, sfn, actor, "dev"), run_stage(client, sfn, actor, "test")]
    actor["value"] = principal("actor:preparer")
    ref = prepare_stage(client, "prod").json()["hookup_ref"]
    assert client.post(f"/v1/execute/hookups/{ref}/approve").status_code == 403  # the preparer may not approve prod
    actor["value"] = principal("actor:executor-2")
    approved = client.post(f"/v1/execute/hookups/{ref}/approve")
    assert approved.status_code == 200, approved.text
    arns.append(approved.json()["execution_arn"])
    assert len(set(arns)) == 3  # the evidence: three execution ARNs ...
    record = table.get("use-case:probe", "prod", kit().digest)  # ... and one approval record bound to the test run
    assert record.approved_by == "actor:executor-2" and record.promoted_from.execution_arn == arns[1]
    assert {json.loads(item["input"])["kit_digest"] for item in sfn.executions.values()} == {kit().digest}


def test_a_prod_promotion_prepared_against_one_test_run_is_refused_after_test_re_runs(wired):  # D2
    client, sfn, _table, actor, _clock = wired
    run_stage(client, sfn, actor, "dev")
    run_stage(client, sfn, actor, "test")
    actor["value"] = principal("actor:preparer")
    stale = prepare_stage(client, "prod").json()["hookup_ref"]
    run_stage(client, sfn, actor, "test", attempt=2)
    actor["value"] = principal("actor:approver")
    refused = client.post(f"/v1/execute/hookups/{stale}/approve")
    assert refused.status_code == 409 and "re-ran" in refused.text
    run_stage(client, sfn, actor, "prod", attempt=2)  # a new attempt binds the new test run


def test_a_later_stage_on_another_bundle_pin_is_refused(wired):  # D8
    client, sfn, _table, actor, _clock = wired
    run_stage(client, sfn, actor, "dev")
    actor["value"] = principal("actor:preparer")
    assert prepare_stage(client, "test", inputs={"bundle": "pin-4"}).status_code == 409


def test_a_role_boundary_and_a_memory_expiry_given_by_parameter_or_default_are_read():
    template = {"Parameters": {"Boundary": {"Type": "String"}, "Days": {"Type": "Number", "Default": 7}},
                "Resources": {"Role": {"Type": "AWS::IAM::Role", "Properties": {"PermissionsBoundary": {"Ref": "Boundary"}}},
                              "Memory": {"Type": "AWS::BedrockAgentCore::Memory", "Properties": {
                                  "EventExpiryDuration": {"Ref": "Days"}, "EncryptionKeyArn": DATA_KEY}}}}
    the_kit = kit()
    report = flow.preflight(kit=the_kit, stage="dev", template=template, parameters={"Boundary": BOUNDARY},
                            bundle=bundle(), hub=hub(), declarations=DECLARATIONS, iam_report=iam_report(the_kit),
                            iam_analysis="block", boundary_arn=BOUNDARY)
    results = {item.rule_id: item.status for item in report.results}
    assert results["iam:boundary:Role"] is RuleStatus.MET and results["hub:memory:Memory"] is RuleStatus.MET
    assert flow.boundary_results(template, boundary_arn=BOUNDARY, denied_actions=())[0].status is RuleStatus.MISSING


OWN_KEY_TEMPLATE = {
    "Resources": {
        "Key": {"Type": "AWS::KMS::Key", "Properties": {"KeyPolicy": {"Statement": [
            {"Sid": "Root", "Effect": "Allow", "Principal": {"AWS": {"Fn::Sub": "arn:${AWS::Partition}:iam::${AWS::AccountId}:root"}},
             "Action": "kms:*", "Resource": "*"},
            {"Sid": "Indexing", "Effect": "Allow", "Principal": {"Service": "indexing.s3vectors.amazonaws.com"},
             "Action": "kms:Decrypt", "Resource": "*",
             "Condition": {"StringEquals": {"aws:SourceAccount": {"Ref": "AWS::AccountId"}}}}]}}},
        "Memory": {"Type": "AWS::BedrockAgentCore::Memory", "Properties": {"EncryptionKeyArn": {"Fn::GetAtt": "Key.Arn"}}},
        "Vectors": {"Type": "AWS::S3Vectors::VectorBucket", "Properties": {
            "EncryptionConfiguration": {"KmsKeyArn": {"Fn::GetAtt": ["Key", "Arn"]}}}},
    }
}
OWN_KEY_RULES = KeysStorageRules(kms_key_arns=(DATA_KEY,), key_policy_pattern_ref=flow.BUILD_USE_CASE_KEY_PATTERN)


def _own_key_status(template=OWN_KEY_TEMPLATE, rules=OWN_KEY_RULES, key_mode="per_use_case", parameters=None):
    results = flow.key_results(template, rules, parameters or {}, key_mode)
    return results[0].status, results[0].reason


def _rotating(rotation):
    template = copy.deepcopy(OWN_KEY_TEMPLATE)
    template["Conditions"] = {"PerPurposeKeys": {"Fn::Equals": [{"Ref": "KeyMode"}, "per_purpose"]}}
    template["Resources"]["Key"]["Properties"]["EnableKeyRotation"] = rotation
    return template


def test_the_kits_own_key_is_approved_in_both_key_modes_with_the_build_pattern_and_one_key_for_all():
    assert _own_key_status() == (RuleStatus.MET, "")
    assert _own_key_status(key_mode=None)[0] is RuleStatus.MISSING
    assert _own_key_status(key_mode="per_stage")[0] is RuleStatus.MISSING
    assert "do not name" in _own_key_status(rules=KeysStorageRules(kms_key_arns=(DATA_KEY,)))[1]
    other = copy.deepcopy(OWN_KEY_TEMPLATE)
    other["Resources"]["Vectors"]["Properties"]["EncryptionConfiguration"]["KmsKeyArn"] = DATA_KEY
    assert "does not use the kit's one key" in _own_key_status(other)[1]
    two = copy.deepcopy(OWN_KEY_TEMPLATE)
    two["Resources"]["Second"] = copy.deepcopy(two["Resources"]["Key"])
    assert "2 keys" in _own_key_status(two)[1]


def test_per_purpose_requires_the_one_use_case_key_to_rotate_and_per_use_case_does_not():
    by_mode = {"Fn::If": ["PerPurposeKeys", True, False]}
    prod = {"KeyMode": "per_purpose"}
    assert _own_key_status(_rotating(by_mode), key_mode="per_purpose", parameters=prod) == (RuleStatus.MET, "")
    assert _own_key_status(_rotating(True), key_mode="per_purpose")[0] is RuleStatus.MET
    assert _own_key_status(_rotating("true"), key_mode="per_purpose")[0] is RuleStatus.MET
    assert _own_key_status(_rotating(by_mode), key_mode="per_use_case", parameters={"KeyMode": "per_use_case"}) \
        == (RuleStatus.MET, "")
    # The kit says per_purpose but its stage file sets the demo mode: the key would not rotate.
    refused = [_own_key_status(_rotating(by_mode), key_mode="per_purpose", parameters={"KeyMode": "per_use_case"}),
               _own_key_status(OWN_KEY_TEMPLATE, key_mode="per_purpose"),
               _own_key_status(_rotating(False), key_mode="per_purpose"),
               _own_key_status(_rotating(by_mode), key_mode="per_purpose"),  # unresolved parameter fails closed
               _own_key_status(_rotating({"Fn::If": ["Missing", True, False]}), key_mode="per_purpose", parameters=prod)]
    for status, reason in refused:
        assert status is RuleStatus.MISSING and "rotation" in reason


@pytest.mark.parametrize("statement", [
    {"Effect": "Allow", "Principal": "*", "Action": "kms:Decrypt", "Resource": "*"},
    {"Effect": "Allow", "Principal": {"AWS": "arn:aws:iam::999999999999:root"}, "Action": "kms:*", "Resource": "*"},
    {"Effect": "Allow", "Principal": {"Service": "logs.amazonaws.com"}, "Action": "kms:*", "Resource": "*",
     "Condition": {"StringEquals": {"aws:SourceAccount": {"Ref": "AWS::AccountId"}}}},
    {"Effect": "Allow", "Principal": {"Service": "logs.amazonaws.com"}, "Action": "kms:Decrypt", "Resource": "*"},
])
def test_a_key_policy_outside_the_build_pattern_is_refused(statement):
    template = copy.deepcopy(OWN_KEY_TEMPLATE)
    template["Resources"]["Key"]["Properties"]["KeyPolicy"]["Statement"].append(statement)
    status, reason = _own_key_status(template)
    assert status is RuleStatus.MISSING and "grants outside the pattern" in reason


# --- deploy readiness (track C): guarded cleanup, attempt receipt, doctor -------------------------------------
# Attempt 5 (2026-11-11T02:58Z, stack aigp-hookup-use-case-probe-dev): the stage role lacked
# bedrock:ListTagsForResource, s3vectors:ListTagsForResource and kms:GenerateDataKeyWithoutPlaintext; rollback
# could not delete two GatewayTargets still CREATING and the stack ended ROLLBACK_FAILED.

STAGE_ROLE = "arn:aws:iam::111122223333:role/aigp-np-stage-dev-StageServiceRole-AbC"
PROBE_STACK = "aigp-hookup-use-case-probe-dev"
PROBE_STACK_ID = f"arn:aws:cloudformation:us-west-2:111122223333:stack/{PROBE_STACK}/ae044f70"
A5 = datetime(2026, 11, 11, 2, 57, 49, tzinfo=UTC)
A5_EVENTS = [  # (seconds after A5, logical id, type, status, reason) as DescribeStackEvents returned them
    (18, "Guardrail", "AWS::Bedrock::Guardrail", "CREATE_FAILED", "Access denied for operation 'AWS::Bedrock::Guardrail'."),
    (18, "PrimaryModelTarget", "AWS::BedrockAgentCore::GatewayTarget", "CREATE_FAILED", "Resource creation cancelled"),
    (18, "VectorIndex", "AWS::S3Vectors::Index", "CREATE_FAILED", "Resource creation cancelled"),
    (19, "Memory", "AWS::BedrockAgentCore::Memory", "CREATE_FAILED", "Provided encryption key is missing required "
     "kms:GenerateDataKeyWithoutPlaintext permission."),
    (21, "PrimaryModelTarget", "AWS::BedrockAgentCore::GatewayTarget", "DELETE_FAILED",
     "DeleteGatewayTarget operation can't be performed on target when it is in Creating state."),
    (21, "UseCaseKey", "AWS::KMS::Key", "CREATE_FAILED", "Resource creation cancelled"),
]
A5_TRAIL = [  # (seconds after A5, event source, event name, error code) by the stage role, from LookupEvents
    (4, "lambda.amazonaws.com", "GetAccountSettings20160819", "AccessDenied"),
    (16, "s3vectors.amazonaws.com", "ListTagsForResource", "AccessDeniedException"),
    (17, "bedrock.amazonaws.com", "ListTagsForResource", "AccessDenied"),
    (17, "kms.amazonaws.com", "Decrypt", "DryRunOperationException"),
    (18, "kms.amazonaws.com", "GenerateDataKeyWithoutPlaintext", "AccessDenied"),
    (18, "bedrock-agentcore.amazonaws.com", "CreateMemory", "ValidationException"),
    (21, "bedrock-agentcore.amazonaws.com", "DeleteGatewayTarget", "ValidationException"),
]


def trail_event(seconds, source, name, code, role=STAGE_ROLE):
    """A CloudTrail event at an offset from the attempt start."""
    record = {"eventTime": (A5 + timedelta(seconds=seconds)).isoformat(), "eventSource": source, "eventName": name,
              "errorCode": code, "errorMessage": f"not authorized to perform: {name}",
              "userIdentity": {"type": "AssumedRole", "sessionContext": {"sessionIssuer": {"arn": role}}}}
    return {"CloudTrailEvent": json.dumps(record)}


@shaped("cloudformation", "cloudcontrol")
class FakeStageStack:
    """The hook-up stack and its GatewayTargets as CloudFormation and Cloud Control report them over time."""

    def __init__(self, statuses, targets=("CREATING", "READY")):
        self.statuses, self.targets, self.calls = list(statuses), list(targets), []

    def describe_stacks(self, *, StackName):
        """Record the call and return the next stack status."""
        self.calls.append(("describe_stacks", StackName))
        status = self.statuses.pop(0) if len(self.statuses) > 1 else self.statuses[0]
        if status is None:
            raise ClientError({"Error": {"Code": "ValidationError", "Message": f"Stack with id {StackName} does not exist"}},
                              "DescribeStacks")
        return {"Stacks": [{"StackName": PROBE_STACK, "StackId": PROBE_STACK_ID, "StackStatus": status,
                            "Outputs": [{"OutputKey": "KnowledgeBaseId", "OutputValue": "KB12345678"}]}]}

    def list_stack_resources(self, *, StackName, NextToken=None):
        """Record the call and list the stack resources."""
        self.calls.append(("list_stack_resources", StackName))
        return {"StackResourceSummaries": [
            {"LogicalResourceId": "PrimaryModelTarget", "ResourceType": "AWS::BedrockAgentCore::GatewayTarget",
             "PhysicalResourceId": "aigp-np-gw-z6|FUPURNSAYS", "ResourceStatus": "DELETE_FAILED"},
            {"LogicalResourceId": "Guardrail", "ResourceType": "AWS::Bedrock::Guardrail", "ResourceStatus": "DELETE_COMPLETE"}]}

    def get_resource(self, *, TypeName, Identifier):
        """Return the gateway target resource."""
        assert (TypeName, Identifier) == ("AWS::BedrockAgentCore::GatewayTarget", "aigp-np-gw-z6|FUPURNSAYS")
        status = self.targets.pop(0) if len(self.targets) > 1 else self.targets[0]
        return {"ResourceDescription": {"Identifier": Identifier, "Properties": json.dumps({"Status": status})}}

    def describe_stack_events(self, *, StackName, NextToken=None):
        """Return the deleted stack's events, read by its ID."""
        assert StackName == PROBE_STACK_ID  # the deleted stack is read by its ID
        before = [{"Timestamp": A5 - timedelta(days=1), "LogicalResourceId": "Old", "ResourceType": "AWS::IAM::Role",
                   "ResourceStatus": "CREATE_FAILED", "ResourceStatusReason": "an earlier attempt"}]
        return {"StackEvents": before + [
            {"Timestamp": A5 + timedelta(seconds=seconds), "LogicalResourceId": logical, "ResourceType": kind,
             "ResourceStatus": status, "ResourceStatusReason": reason} for seconds, logical, kind, status, reason in A5_EVENTS]}


@shaped("cloudtrail")
class FakeTrail:
    """Fake CloudTrail client over events, split into pages."""
    def __init__(self, events, pages=1):
        self.events, self.pages, self.calls = events, pages, []

    def lookup_events(self, **kwargs):
        """Record the call and return the next page of events."""
        self.calls.append(kwargs)
        more = len(self.calls) < self.pages
        return {"Events": self.events if len(self.calls) == 1 else [], **({"NextToken": "t"} if more else {})}


def aftercare_deps(table, stack, trail=None):
    """Lambda dependencies for the aftercare steps, 20 minutes after the attempt."""
    deps = lambda_deps(table, clock=FixedClock(A5 + timedelta(minutes=20)))
    deps.stacks = deps.cloudcontrol = stack
    deps.cloudtrail, deps.stage_roles = trail, {("use-case:probe", "dev"): hookup_lambda.StageRole(STAGE_ROLE, "probe")}
    return deps


ATTEMPT_5 = {**IDS, "attempt_seq": 5}


def test_attempt_5_cleanup_waits_for_the_creating_target_then_deletes_and_records_each_decision(table):
    deps = aftercare_deps(table, FakeStageStack(["ROLLBACK_FAILED", "ROLLBACK_FAILED", "DELETE_IN_PROGRESS", None]))
    with pytest.raises(flow.ApprovalMissing):  # digest-approved: no approval, no delete
        hookup_lambda.dispatch({**ATTEMPT_5, "step": "cleanup"}, deps)
    approve(table, clock=FixedClock(A5))
    actions = [hookup_lambda.dispatch({**ATTEMPT_5, "step": "cleanup", "polls": n}, deps) for n in range(4)]
    assert [item["action"] for item in actions] == ["wait", "delete", "settling", "gone"]
    assert actions[0]["pending"] == ["PrimaryModelTarget:CREATING"] and actions[1]["stack_id"] == PROBE_STACK_ID
    assert {name for kind, name in deps.stacks.calls if kind == "describe_stacks"} == {PROBE_STACK}
    receipt = deps.documents[flow.receipt_ref("use-case:probe", "dev", 5)].attributes
    assert receipt["cleanup"]["action"] == "gone" and receipt["cleanup"]["polls"] == 3 and receipt["kit_digest"] == DIGEST


def test_attempt_6_diagnose_after_the_real_cleanup_reads_the_deleted_stack_by_its_id(table):
    # Attempt 6 reported stack_failures 0: the final "gone" poll dropped the stack ID from the receipt, so Diagnose
    # read the deleted stack by name ("does not exist"). The receipt now keeps the ID an earlier poll saw.
    deps = aftercare_deps(table, FakeStageStack(["ROLLBACK_FAILED", "ROLLBACK_FAILED", "DELETE_IN_PROGRESS", None]),
                          FakeTrail([]))
    approve(table, clock=FixedClock(A5))
    for n in range(4):
        hookup_lambda.dispatch({**ATTEMPT_5, "step": "cleanup", "polls": n}, deps)
    receipt = deps.documents[flow.receipt_ref("use-case:probe", "dev", 5)].attributes
    assert receipt["cleanup"]["action"] == "gone" and receipt["cleanup"]["stack_id"] == PROBE_STACK_ID
    result = hookup_lambda.dispatch({**ATTEMPT_5, "step": "diagnose", "started_at": "2026-11-11T02:57:49Z",
                                     "failure": {"Error": "StackFailed", "Cause": "x"}}, deps)
    assert result["stack_failures"] == 6


@pytest.mark.parametrize("status, action", [("CREATE_COMPLETE", "left"), ("UPDATE_ROLLBACK_COMPLETE", "left"),
                                            ("UPDATE_COMPLETE", "left"), ("ROLLBACK_IN_PROGRESS", "settling"),
                                            ("REVIEW_IN_PROGRESS", "delete"), ("ROLLBACK_COMPLETE", "delete"),
                                            ("DELETE_FAILED", "left")])
def test_cleanup_deletes_only_a_failed_create_of_this_hookups_own_stack(status, action):
    stack = {"StackName": PROBE_STACK, "StackId": PROBE_STACK_ID, "StackStatus": status}
    assert flow.cleanup_decision(stack, expected_name=PROBE_STACK).action == action
    with pytest.raises(flow.CleanupRefused):
        flow.cleanup_decision({**stack, "StackName": "aigp-shared-gateway"}, expected_name=PROBE_STACK)


def test_attempt_5_receipt_lists_the_failure_failed_resources_and_the_stage_roles_cloudtrail_errors(table):
    stack = FakeStageStack([None])
    noise = [trail_event(5, "kms.amazonaws.com", "Decrypt", "AccessDenied", role="arn:aws:iam::111122223333:role/other")]
    deps = aftercare_deps(table, stack, FakeTrail([trail_event(*row) for row in A5_TRAIL] + noise))
    flow.record_receipt(deps.documents, use_case_ref="use-case:probe", stage="dev", attempt_seq=5, kit_digest=DIGEST,
                        section="cleanup", value={"action": "gone", "stack_id": PROBE_STACK_ID})
    failure = {"Error": "StackFailed", "Cause": "The stack did not reach CREATE_COMPLETE or UPDATE_COMPLETE."}
    result = hookup_lambda.dispatch({**ATTEMPT_5, "step": "diagnose", "started_at": "2026-11-11T02:57:49Z",
                                     "failure": failure}, deps)
    assert result == {"stack_failures": 6, "cloudtrail_errors": 6}
    receipt = deps.documents[flow.receipt_ref("use-case:probe", "dev", 5)].attributes
    assert receipt["failure"] == {"error": "StackFailed", "cause": failure["Cause"]}  # unchanged
    assert [item["logical_id"] for item in receipt["stack_failures"]][:2] == ["Guardrail", "PrimaryModelTarget"]
    trail = receipt["cloudtrail"]
    denied = {item["action"]: item["resource_type"] for item in trail["errors"] if item["denied"]}
    assert denied == {"lambda:GetAccountSettings": None, "s3vectors:ListTagsForResource": "AWS::S3Vectors::Index",
                      "bedrock:ListTagsForResource": "AWS::Bedrock::Guardrail",
                      "kms:GenerateDataKeyWithoutPlaintext": "AWS::KMS::Key"}
    assert [item["action"] for item in trail["errors"]][:4] == list(denied)  # denials first, by time
    assert {item["action"] for item in trail["errors"] if not item["denied"]} == {
        "bedrock-agentcore:CreateMemory", "bedrock-agentcore:DeleteGatewayTarget"}  # DryRun is not an error
    by_action = {item["action"]: item for item in trail["errors"]}
    assert by_action["bedrock-agentcore:DeleteGatewayTarget"]["resource_type"] == "AWS::BedrockAgentCore::GatewayTarget"
    assert by_action["bedrock-agentcore:CreateMemory"]["resource_type"] == "AWS::BedrockAgentCore::Memory"
    assert trail["window"][0] == "2026-11-11T02:57:49+00:00" and trail["truncated"] is False
    assert deps.cloudtrail.calls[0]["LookupAttributes"] == [{"AttributeKey": "Username", "AttributeValue": "AWSCloudFormation"}]


def test_the_receipt_maps_a_denial_to_the_modules_catalog_line_and_marks_a_truncated_trail(table):
    class Module(flow.BuiltinRequirements):
        def catalog_line(self, resource_type, action):
            return f"{resource_type}: {action}"

    deps = aftercare_deps(table, FakeStageStack([None]), FakeTrail([trail_event(*A5_TRAIL[2])], pages=99))
    deps.requirements = Module()
    flow.record_receipt(deps.documents, use_case_ref="use-case:probe", stage="dev", attempt_seq=5, kit_digest=DIGEST,
                        section="cleanup", value={"stack_id": PROBE_STACK_ID})
    hookup_lambda.dispatch({**ATTEMPT_5, "step": "diagnose", "started_at": "2026-11-11T02:57:49Z", "failure": {}}, deps)
    trail = deps.documents[flow.receipt_ref("use-case:probe", "dev", 5)].attributes["cloudtrail"]
    assert trail["errors"][0]["catalog_line"] == "AWS::Bedrock::Guardrail: bedrock:ListTagsForResource"
    assert trail["truncated"] is True and len(deps.cloudtrail.calls) == hookup_lambda.PAGES_MAX


COMPLETE_JOB = {"ingestionJobId": "J1", "status": "COMPLETE", "statistics": {
    "numberOfDocumentsScanned": 10, "numberOfNewDocumentsIndexed": 10, "numberOfDocumentsFailed": 0}}


@shaped("bedrock-agentcore-control", "bedrock-agentcore", "bedrock-agent-runtime", "bedrock-agent")
class FakeDoctor:
    """Fake AgentCore and Bedrock clients for the hook-up doctor checks."""
    def __init__(self, runtime="READY", target="READY", retrieve=None, memory_read=None, jobs=(COMPLETE_JOB,),
                 results=1, indexed=10):
        self.runtime, self.target, self.retrieve_error, self.memory_read = runtime, target, retrieve, memory_read
        self.events, self.jobs, self.results, self.indexed = {}, list(jobs), results, indexed

    def list_knowledge_base_documents(self, *, knowledgeBaseId, dataSourceId, maxResults, nextToken=None):
        # Two pages: the doctor follows nextToken; a deleted document (DR26) is no longer listed.
        """List the knowledge base documents in two pages."""
        details = [{"status": "INDEXED", "identifier": {"s3": {"uri": f"s3://b/docs/{n}.md"}}}
                   for n in range(self.indexed)] + [{"status": "FAILED"}]
        half = len(details) // 2
        return {"documentDetails": details[half:]} if nextToken else {"documentDetails": details[:half],
                                                                       "nextToken": "page-2"}

    def get_agent_runtime(self, *, agentRuntimeId):
        """Return the runtime status."""
        return {"status": self.runtime}

    def get_memory(self, *, memoryId):
        """Report the memory as active."""
        return {"memory": {"status": "ACTIVE"}}

    def get_gateway_target(self, *, gatewayIdentifier, targetId):
        """Return the target status."""
        return {"status": self.target}

    def create_event(self, *, memoryId, actorId, sessionId, eventTimestamp, payload):
        """Write the doctor's memory probe event."""
        assert (memoryId, actorId) == ("probe_memory-a1b2c3d4e5", "aigp-hookup-doctor") and sessionId == "aigp-hookup-doctor-dev-5"
        self.events = {"e1": payload if self.memory_read is None else [{"blob": self.memory_read}]}
        return {"event": {"eventId": "e1"}}

    def get_event(self, *, memoryId, actorId, sessionId, eventId):
        """Return a written event."""
        return {"event": {"eventId": eventId, "payload": self.events[eventId]}}

    def delete_event(self, *, memoryId, actorId, sessionId, eventId):
        """Delete a written event."""
        del self.events[eventId]

    def retrieve(self, **kwargs):
        """Return the retrieval results, or raise the configured error."""
        if self.retrieve_error:
            raise self.retrieve_error
        return {"retrievalResults": [{"content": {"text": "x"}}] * self.results}

    def list_ingestion_jobs(self, *, knowledgeBaseId, dataSourceId, maxResults, sortBy):
        """List the latest ingestion job."""
        assert (knowledgeBaseId, dataSourceId, maxResults) == ("KB12345678", "DS12345678", 1)
        return {"ingestionJobSummaries": self.jobs[:1]}


OUTPUTS = {"RuntimeArn": "arn:aws:bedrock-agentcore:us-west-2:111122223333:runtime/probe_runtime-abc", "MemoryId": "probe_memory-a1b2c3d4e5",
           "KnowledgeBaseId": "KB12345678", "KnowledgeBaseSourceId": "DS12345678", "PrimaryModelTargetId": "T1",
           "SecondaryModelTargetId": "T2"}


def doctor_deps(table, status="CREATE_COMPLETE", **fake):
    """Aftercare dependencies with the doctor fakes and a stack status."""
    deps = aftercare_deps(table, FakeStageStack([status]))
    stack = deps.stacks
    stack.describe_stacks = lambda *, StackName: {"Stacks": [{"StackName": StackName, "StackStatus": status, "Outputs": [
        {"OutputKey": key, "OutputValue": value} for key, value in OUTPUTS.items()]}]}
    deps.gateway = deps.knowledge = deps.memory = deps.ingestion = FakeDoctor(**fake)
    return deps


def test_the_doctor_records_each_dependency_and_never_passes_a_call_it_could_not_make(table):
    deps = doctor_deps(table)
    assert hookup_lambda.dispatch({**ATTEMPT_5, "step": "doctor"}, deps) == {"status": "incomplete"}
    checks = {item["name"]: item for item in deps.documents[flow.receipt_ref("use-case:probe", "dev", 5)]
              .attributes["doctor"]["checks"]}
    assert {name: item["status"] for name, item in checks.items()} == {
        "stack": "passed", "agent": "unknown", "memory": "passed", "knowledge-base": "passed", "model": "unknown"}
    assert "runtime READY" in checks["agent"]["detail"]
    assert checks["knowledge-base"]["detail"] == ("ingestion job J1 COMPLETE, 10 document(s) scanned; "
                                                   "retrieve answered with 1 result(s); the kit pins no docs "
                                                   "manifest, indexed count not checked")
    assert "written, read back and deleted" in checks["memory"]["detail"] and deps.memory.events == {}


def test_the_doctor_reports_a_deployed_artifact_whose_record_is_no_longer_approved_without_failing(table):
    deps = doctor_deps(table)
    deps.registry = FakeRegistry(status="DEPRECATED")
    registry = {"deployed": {ARTIFACT: kit(bundle()).digest}, "records": {ARTIFACT: RECORD_REF}}
    assert hookup_lambda.dispatch({**ATTEMPT_5, "step": "doctor", "registry": registry}, deps) == {"status": "incomplete"}
    receipt = deps.documents[flow.receipt_ref("use-case:probe", "dev", 5)].attributes["doctor"]
    assert receipt["registry_unapproved"] == f"record not approved for {ARTIFACT} (DEPRECATED) [registry_record_not_approved]"


@pytest.mark.parametrize("fake, check, code", [
    ({"runtime": "CREATE_FAILED"}, "agent", "DoctorFailed"),
    ({"target": "FAILED"}, "model", "DoctorFailed"),
    ({"retrieve": ClientError({"Error": {"Code": "AccessDeniedException", "Message": "no"}}, "Retrieve")},
     "knowledge-base", "AccessDeniedException"),
    ({"memory_read": "another event"}, "memory", "DoctorFailed"),
    ({"jobs": ()}, "knowledge-base", "DoctorFailed"),  # the 2026-11-13 gap: never ingested, retrieve answers empty
    ({"jobs": ({**COMPLETE_JOB, "statistics": {"numberOfDocumentsScanned": 0}},)}, "knowledge-base", "DoctorFailed"),
    ({"jobs": ({**COMPLETE_JOB, "status": "IN_PROGRESS"},)}, "knowledge-base", "DoctorFailed"),
    ({"results": 0}, "knowledge-base", "DoctorFailed"),
])
def test_a_failed_dependency_call_fails_the_doctor_typed_and_in_the_receipt(table, fake, check, code):
    deps = doctor_deps(table, **fake)
    with pytest.raises(flow.DoctorFailed, match=check):
        hookup_lambda.dispatch({**ATTEMPT_5, "step": "doctor"}, deps)
    report = deps.documents[flow.receipt_ref("use-case:probe", "dev", 5)].attributes["doctor"]
    assert report["status"] == "failed"
    assert [(item["name"], item["error_code"]) for item in report["checks"] if item["status"] == "failed"] == [(check, code)]


def test_the_doctor_fails_a_stack_that_is_not_complete(table):
    with pytest.raises(flow.DoctorFailed, match="stack"):
        hookup_lambda.dispatch({**ATTEMPT_5, "step": "doctor"}, doctor_deps(table, status="UPDATE_ROLLBACK_COMPLETE"))


@shaped("bedrock-agent")
class FakeIngestion:
    """Fake knowledge base ingestion that reports the given statuses."""
    def __init__(self, *statuses):
        self.statuses, self.started = list(statuses), []

    def _job(self):
        status = self.statuses.pop(0) if len(self.statuses) > 1 else self.statuses[0]
        failed = 1 if status == "PARTIAL" else 0
        return {"ingestionJob": {"ingestionJobId": "J1", "status": "COMPLETE" if failed else status,
                                 "statistics": {"numberOfDocumentsScanned": 10, "numberOfNewDocumentsIndexed": 10 - failed,
                                                "numberOfDocumentsFailed": failed}}}

    def start_ingestion_job(self, *, knowledgeBaseId, dataSourceId, clientToken, description):
        """Start one ingestion job."""
        assert (knowledgeBaseId, dataSourceId) == ("KB12345678", "DS12345678")
        self.started.append(clientToken)
        return self._job()

    def get_ingestion_job(self, *, knowledgeBaseId, dataSourceId, ingestionJobId):
        """Return the next ingestion status."""
        assert ingestionJobId == "J1"
        return self._job()


def test_ingest_starts_one_job_per_attempt_and_retries_read_it_until_complete(table):
    deps = doctor_deps(table)
    deps.ingestion = FakeIngestion("STARTING", "IN_PROGRESS", "COMPLETE")
    event = {**ATTEMPT_5, "step": "ingest"}
    for _ in range(2):
        with pytest.raises(flow.IngestionPending):
            hookup_lambda.dispatch(event, deps)
    result = hookup_lambda.dispatch(event, deps)
    assert result == {"ingestion_job_id": "J1", "status": "COMPLETE", "documents_scanned": 10, "documents_indexed": 10,
                      "documents_failed": 0, "documents_deleted": 0, "docs_manifest_digest": None}
    assert deps.ingestion.started == [hookup_lambda.ingestion_token(event)]  # retries read the job, never restart it
    assert re.fullmatch(r"[a-zA-Z0-9](-*[a-zA-Z0-9]){32,256}", deps.ingestion.started[0])
    assert deps.documents[flow.receipt_ref("use-case:probe", "dev", 5)].attributes["ingestion"] == result


@pytest.mark.parametrize("status", ["FAILED", "STOPPED", "PARTIAL"])
def test_ingest_fails_typed_when_the_job_did_not_index_every_document(table, status):
    deps = doctor_deps(table)
    deps.ingestion = FakeIngestion(status)
    with pytest.raises(flow.IngestionFailed):
        hookup_lambda.dispatch({**ATTEMPT_5, "step": "ingest"}, deps)
    assert "failure" in deps.documents[flow.receipt_ref("use-case:probe", "dev", 5)].attributes["ingestion"]


DOCS = {"digest": "sha256:" + "d" * 64, "documents": 10}


def test_the_doctor_fails_when_the_index_does_not_hold_exactly_the_manifest_documents(table):
    event = {**ATTEMPT_5, "step": "doctor", "docs_manifest": DOCS}
    deps = doctor_deps(table)
    hookup_lambda.dispatch(event, deps)
    checks = {item["name"]: item for item in deps.documents[flow.receipt_ref("use-case:probe", "dev", 5)]
              .attributes["doctor"]["checks"]}
    assert checks["knowledge-base"]["status"] == "passed"
    assert checks["knowledge-base"]["detail"].endswith("; 10 document(s) indexed, as the docs manifest lists")
    for indexed in (9, 11):  # a document never ingested, or one removed from the manifest but still indexed
        with pytest.raises(flow.DoctorFailed, match=f"indexes {indexed} document"):
            hookup_lambda.dispatch(event, doctor_deps(table, indexed=indexed))


def test_ingest_skips_only_when_the_kb_the_stack_revision_and_the_docs_digest_are_all_unchanged(table):
    deps = doctor_deps(table)
    revision = {"LastUpdatedTime": "2026-11-14T01:00:00Z"}
    deps.stacks.describe_stacks = lambda *, StackName: {"Stacks": [{
        "StackName": StackName, "StackId": PROBE_STACK_ID, "StackStatus": "UPDATE_COMPLETE", **revision,
        "Outputs": [{"OutputKey": key, "OutputValue": value} for key, value in OUTPUTS.items()]}]}
    deps.ingestion = FakeIngestion("COMPLETE")

    def ingest(attempt, docs=DOCS):
        return hookup_lambda.dispatch({**IDS, "attempt_seq": attempt, "step": "ingest", "docs_manifest": docs}, deps)

    assert ingest(5)["docs_manifest_digest"] == DOCS["digest"] and len(deps.ingestion.started) == 1
    last = deps.documents[flow.ingested_ref("use-case:probe", "dev")].attributes
    assert last["docs_manifest_digest"] == DOCS["digest"] and last["stack_id"] == PROBE_STACK_ID
    # Same KB, same stack revision (a no-change change set), same docs: nothing to sync.
    assert ingest(6) == {"skipped": True, "ingestion_job_id": "J1", "docs_manifest_digest": DOCS["digest"]}
    assert len(deps.ingestion.started) == 1
    # A docs-only kit: the change set has no changes but the digest differs, so the flow ingests.
    other = {**DOCS, "digest": "sha256:" + "e" * 64}
    assert "skipped" not in ingest(7, other) and len(deps.ingestion.started) == 2
    revision["LastUpdatedTime"] = "2026-11-14T02:00:00Z"  # the stack changed (a new inclusion prefix, say)
    assert "skipped" not in ingest(8, other) and len(deps.ingestion.started) == 3
    assert "skipped" not in ingest(9, None) and len(deps.ingestion.started) == 4  # no pin: always ingest



@pytest.mark.parametrize("setting", [False, True, None])  # off, on, missing (owner 2026-12-12)
def test_the_switch_lets_the_preparer_approve_and_reapprove_a_hookup_only_when_off(table, separation_of_duties, setting):
    separation_of_duties(setting)
    same = dict(**IDS, approved_by="actor:same", prepared_by="actor:same", window_hours=4)
    if setting is not False:
        with pytest.raises(ValueError, match="preparer"):
            flow.record_approval(table, **same, clock=FixedClock(T0))
        return
    approval = flow.record_approval(table, **same, clock=FixedClock(T0))
    assert approval.separation_of_duties == "off (demo)" and flow.require_approval(table, **IDS, clock=FixedClock(T0))
    fresh, _token = flow.reapprove(table, **same, clock=FixedClock(approval.not_after + timedelta(minutes=1)))
    assert fresh.separation_of_duties == "off (demo)" and fresh.approval_seq == 2


def test_a_stored_self_approval_needs_the_recorded_waiver():
    approval = dict(**IDS, approved_by="actor:same", prepared_by="actor:same", approved_at=T0,
                    not_after=T0 + timedelta(hours=1))
    with pytest.raises(ValueError, match="preparer"):
        flow.StageApproval(**approval)
    assert flow.StageApproval(**approval, separation_of_duties="off (demo)").approved_by == "actor:same"
