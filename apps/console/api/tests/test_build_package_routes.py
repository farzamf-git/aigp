"""Build package, Memory and strategy-draft routes (#830 steps 4 and 7): read-only, fail closed, AWS errors unmasked."""
from __future__ import annotations

import hashlib
import io
import json

import pytest
from botocore.exceptions import ClientError
from fastapi import FastAPI, HTTPException
from fastapi.testclient import TestClient

from agentic_harness.core.control_bundle import MemoryRules, MemoryStrategyRule, MemoryStrategyType
from agentic_harness.shared.identity import PrincipalIdentity, PrincipalType
from apps.console.api.tests.aws_shapes import shaped
from apps.console.api.tests.test_hookup_flow import KIT_KEY, bundle, kit, kit_bytes, sign
from aigp_console_api.auth import ConsolePrincipal, resolve_principal
from aigp_console_api.build_package import AwsBuildPackageReader
from aigp_console_api.build_routes import build_router
from aigp_console_api.contracts import WorkerDocument
from aigp_console_api.hookup_routes import latest_ref, record_latest
from aigp_console_api.onboarding.hookup_lambda import stack_name

APP = "application:reference"
ACCOUNT = KIT_KEY.split(":")[4]  # the hook-up tests' fake account; this file holds no literal (value owners T9.8)
USE_CASE_KEY = f"arn:aws:kms:us-west-2:{ACCOUNT}:key/44444444-4444-4444-4444-444444444444"
IMAGE = f"{ACCOUNT}.dkr.ecr.us-west-2.amazonaws.com/probe@sha256:" + "b" * 64
RULES = MemoryRules(event_expiry_days=30, record_expiry_days=90, strategies=(
    MemoryStrategyRule(name="facts", type=MemoryStrategyType.SEMANTIC, record_expiry_days=60),))
TEMPLATE = {"Resources": {"Memory": {"Type": "AWS::BedrockAgentCore::Memory", "Properties": {
    "Name": "probe_memory", "EventExpiryDuration": 30, "MemoryStrategies": [
        {"SemanticMemoryStrategy": {"Name": "facts", "Namespaces": ["/facts/{actorId}"],
                                    "RecordExpirySpecification": {"RecordExpiryDurationDays": 60}}}]}}}}
PARAMETERS = [{"ParameterKey": "UseCaseKeyArn", "ParameterValue": USE_CASE_KEY},
              {"ParameterKey": "RuntimeImageUri", "ParameterValue": IMAGE}]


def error(code, message="denied by test", operation="Op"):
    """A ClientError with the given code, message and operation."""
    return ClientError({"Error": {"Code": code, "Message": message}}, operation)


@shaped("s3")
class FakeS3:
    """Fake S3 client serving versioned objects; can be set to fail."""
    def __init__(self):
        self.objects, self.fail = {}, None

    def get_object(self, *, Bucket, Key, VersionId):
        """Return the pinned object version, or raise the configured or NoSuchVersion error."""
        if self.fail:
            raise self.fail
        if (Bucket, Key, VersionId) not in self.objects:
            raise error("NoSuchVersion", "The specified version does not exist.")
        return {"Body": io.BytesIO(self.objects[(Bucket, Key, VersionId)])}


@shaped("kms")
class FakeKms:
    """Fake KMS client for an enabled customer key; can be set to fail."""
    fail = None

    def describe_key(self, *, KeyId):
        """Return enabled customer-managed key metadata, or raise the configured error."""
        if self.fail:
            raise self.fail
        return {"KeyMetadata": {"Arn": KeyId, "KeyState": "Enabled", "KeyManager": "CUSTOMER"}}

    def get_key_rotation_status(self, *, KeyId):
        """Report yearly rotation as enabled."""
        return {"KeyRotationEnabled": True, "RotationPeriodInDays": 365}


@shaped("cloudformation")
class FakeStacks:
    """Fake CloudFormation client with per-stack outputs."""
    def __init__(self):
        self.stacks = {}

    def describe_stacks(self, *, StackName):
        """Return the stack's outputs, or raise the missing-stack ValidationError."""
        if StackName not in self.stacks:
            raise error("ValidationError", f"Stack with id {StackName} does not exist")
        return {"Stacks": [{"StackName": StackName, "Outputs": self.stacks[StackName]}]}


@shaped("bedrock-agentcore-control")
class FakeMemory:
    """Fake AgentCore Memory control client; can be set to fail."""
    fail = None

    def get_memory(self, *, memoryId):
        """Return an active memory with its strategies, or raise the configured error."""
        if self.fail:
            raise self.fail
        return {"memory": {"id": memoryId, "status": "ACTIVE", "strategies": [
            {"strategyId": "facts-1", "name": "facts", "type": "SEMANTIC", "status": "ACTIVE",
             "namespaces": ["/facts/{actorId}"]}]}}


class State:
    """Console state stub holding only hook-ups."""
    def __init__(self):
        self.hookups = {}


class Access:
    """Fake scope access that allows only the test application."""
    def __init__(self):
        self.seen = []

    def authorize_scope(self, _principal, action, scope_ref):
        """Record the check and refuse any scope other than the test application."""
        self.seen.append((action, scope_ref))
        if scope_ref != APP:
            raise HTTPException(403, "out of scope")

    def permitted_scope(self, *_):
        """Allow every scope."""
        return True

    def authorize_job(self, *_):
        """Allow every job."""
        return None


def principal(*actions):
    """A builder principal with the given actions on the test application."""
    return ConsolePrincipal(identity=PrincipalIdentity(
        principal_type=PrincipalType.HUMAN, subject_key="actor:builder", identity_provider="local",
        security_domain_id="security-domain:reference"), actions=frozenset(actions), scope_refs=frozenset({APP}))


@pytest.fixture
def world():
    s3, kms, stacks, memory = FakeS3(), FakeKms(), FakeStacks(), FakeMemory()
    files = {"template.json": json.dumps(TEMPLATE).encode(), "parameters/dev.json": json.dumps(PARAMETERS).encode()}
    the_bundle = bundle(memory_rules=RULES)
    the_kit = kit(the_bundle=the_bundle, files=files)
    prefix = "hookup-kits/" + the_kit.digest.removeprefix("sha256:") + "/"

    def pin(name, content):
        s3.objects[("source-bucket", prefix + name, "v1")] = content
        return {"bucket": "source-bucket", "key": prefix + name, "version_id": "v1",
                "sha256": hashlib.sha256(content).hexdigest()}

    inputs = {"kit_envelope": pin("kit.envelope.json", sign(kit_bytes(the_kit))),
              "artifacts": {name: pin(name, body) for name, body in files.items()},
              "template_artifact": "template.json", "bundle": pin("bundle.json", the_bundle.model_dump_json().encode())}
    state = State()
    ref = "hookup:use-case:probe:dev:1"
    state.hookups[ref] = WorkerDocument(document_ref=ref, attributes={
        "hookup_ref": ref, "application_ref": APP, "use_case_ref": "use-case:probe", "stage": "dev", "attempt_seq": 1,
        "kit_digest": the_kit.digest, "inputs": inputs})
    record_latest(state.hookups, use_case_ref="use-case:probe", stage="dev", hookup_ref=ref)
    stacks.stacks[stack_name("use-case:probe", "dev", 1)] = [{"OutputKey": "MemoryId", "OutputValue": "probe_memory-a1"},
                                                            {"OutputKey": "UseCaseKeyArn", "OutputValue": USE_CASE_KEY}]
    access = Access()
    reader = AwsBuildPackageReader(bucket="source-bucket", s3=s3, kms=kms, cloudformation=stacks, memory=memory)
    app = FastAPI()
    app.include_router(build_router(state, access, None, package_reader=reader))
    current = {"principal": principal("build:read", "build:edit")}
    app.dependency_overrides[resolve_principal] = lambda: current["principal"]
    return {"client": TestClient(app), "s3": s3, "kms": kms, "stacks": stacks, "memory": memory, "state": state,
            "access": access, "current": current, "kit": the_kit, "prefix": prefix}


PACKAGE = "/v1/build/use-cases/use-case:probe/stages/dev/package"
MEMORY = "/v1/build/use-cases/use-case:probe/stages/dev/memory"
DRAFT = MEMORY + "/strategy-drafts"


def test_the_package_lists_verified_kit_artifacts_the_signed_image_digest_and_the_use_case_key(world):
    body = world["client"].get(PACKAGE).json()
    assert body["package_digest"] == world["kit"].package_digest and body["image_uri"] == IMAGE
    assert {item["name"]: item["status"] for item in body["artifacts"]} == {
        "kit.envelope.json": "verified", "parameters/dev.json": "verified", "template.json": "verified"}
    assert all(item["key"].startswith(world["prefix"]) for item in body["artifacts"])
    assert body["keys"] == [{"key_arn": USE_CASE_KEY, "key_state": "Enabled", "key_manager": "CUSTOMER",
                             "rotation_enabled": True, "rotation_period_days": 365, "alias": None}]


def test_a_missing_version_is_reported_missing_and_changed_bytes_are_never_verified(world):
    pins = world["state"].hookups["hookup:use-case:probe:dev:1"].attributes["inputs"]["artifacts"]
    del world["s3"].objects[("source-bucket", pins["template.json"]["key"], "v1")]
    world["s3"].objects[("source-bucket", pins["parameters/dev.json"]["key"], "v1")] = b"[]"
    statuses = {item["name"]: item["status"] for item in world["client"].get(PACKAGE).json()["artifacts"]}
    assert statuses["template.json"] == "missing" and statuses["parameters/dev.json"] == "differs"


def test_a_pin_outside_the_kit_prefix_is_refused_before_any_read(world):
    pins = world["state"].hookups["hookup:use-case:probe:dev:1"].attributes["inputs"]["artifacts"]
    pins["template.json"] = {**pins["template.json"], "key": "docs/secret.pdf"}
    response = world["client"].get(PACKAGE)
    assert response.status_code == 409 and "outside s3://source-bucket/hookup-kits/" in response.json()["detail"]


@pytest.mark.parametrize(("target", "path"), [("s3", PACKAGE), ("kms", PACKAGE), ("memory", MEMORY)])
def test_an_aws_denial_fails_closed_with_the_aws_code_and_message_unmasked(world, target, path):
    world[target].fail = error("AccessDeniedException", "User: role/console is not authorized to perform it")
    response = world["client"].get(path)
    assert response.status_code == 502
    assert "AccessDeniedException: User: role/console is not authorized to perform it" in response.json()["detail"]


def test_refusals_no_permission_no_record_another_scope_and_unconfigured(world):
    client, current = world["client"], world["current"]
    current["principal"] = principal()
    assert client.get(PACKAGE).status_code == 403
    current["principal"] = principal("build:read")
    assert client.get("/v1/build/use-cases/use-case:other/stages/dev/package").status_code == 404
    assert client.get("/v1/build/use-cases/use-case:probe/stages/d!v/memory").status_code == 422
    assert client.post(DRAFT, json={"type": "SUMMARIZATION", "name": "notes", "namespaces": ["/n"]}).status_code == 403
    world["state"].hookups["hookup:use-case:probe:dev:1"].attributes["application_ref"] = "application:other"
    assert client.get(PACKAGE).status_code == 403
    app = FastAPI()
    app.include_router(build_router(world["state"], world["access"], None, package_reader=None))
    app.dependency_overrides[resolve_principal] = lambda: principal("build:read")
    world["state"].hookups["hookup:use-case:probe:dev:1"].attributes["application_ref"] = APP
    assert TestClient(app).get(PACKAGE).status_code == 503


def test_memory_is_read_from_the_stage_stacks_memory_id_and_a_missing_stack_is_404(world):
    body = world["client"].get(MEMORY).json()
    assert body["memory_id"] == "probe_memory-a1" and body["stack_name"] == stack_name("use-case:probe", "dev", 1)
    assert body["strategies"] == [{"strategy_id": "facts-1", "name": "facts", "type": "SEMANTIC", "status": "ACTIVE",
                                   "namespaces": ["/facts/{actorId}"]}]
    world["stacks"].stacks.clear()
    assert world["client"].get(MEMORY).status_code == 404


def test_the_strategy_draft_is_the_kit_change_checked_by_the_gate_and_mutates_nothing(world):
    before = json.dumps(world["state"].hookups[latest_ref("use-case:probe", "dev")].attributes, sort_keys=True)
    request = {"type": "SUMMARIZATION", "name": "notes", "namespaces": ["/notes/{actorId}"], "record_expiry_days": 31}
    body = world["client"].post(DRAFT, json=request).json()
    assert body["resource"] == "Memory" and body["check"]["status"] == "met"
    assert body["entry"] == {"SummaryMemoryStrategy": {"Name": "notes", "Namespaces": ["/notes/{actorId}"],
                                                       "RecordExpirySpecification": {"RecordExpiryDurationDays": 31}}}
    assert [next(iter(item)) for item in body["memory_strategies"]] == ["SemanticMemoryStrategy", "SummaryMemoryStrategy"]
    assert json.dumps(world["state"].hookups[latest_ref("use-case:probe", "dev")].attributes, sort_keys=True) == before
    # Over the hub's record limit: the draft says what the gate would refuse.
    over = world["client"].post(DRAFT, json={**request, "record_expiry_days": None}).json()["check"]
    assert over["status"] == "missing" and "keeps records longer than 90 days" in over["reason"]
    assert world["client"].post(DRAFT, json={**request, "name": "facts"}).status_code == 409
    assert world["client"].post(DRAFT, json={**request, "type": "CUSTOM"}).status_code == 409


def test_the_kit_envelope_must_be_the_approved_kit(world):
    attributes = world["state"].hookups["hookup:use-case:probe:dev:1"].attributes
    attributes["kit_digest"] = "sha256:" + "d" * 64
    def moved(pin):  # the same bytes under the other digest's prefix, so only the digest check can refuse
        key = pin["key"].replace(world["prefix"], "hookup-kits/" + "d" * 64 + "/")
        world["s3"].objects[("source-bucket", key, "v1")] = world["s3"].objects[("source-bucket", pin["key"], "v1")]
        return {**pin, "key": key}

    attributes["inputs"]["kit_envelope"] = moved(attributes["inputs"]["kit_envelope"])
    attributes["inputs"]["artifacts"] = {name: moved(pin) for name, pin in attributes["inputs"]["artifacts"].items()}
    response = world["client"].get(PACKAGE)
    assert response.status_code == 409 and "not the approved kit" in response.json()["detail"]


def test_a_pin_in_another_bucket_is_refused_before_any_read(world):
    pins = world["state"].hookups["hookup:use-case:probe:dev:1"].attributes["inputs"]["artifacts"]
    pins["template.json"] = {**pins["template.json"], "bucket": "other-use-case-source"}
    world["s3"].fail = AssertionError("no S3 call may happen")
    response = world["client"].get(PACKAGE)
    assert response.status_code == 409 and "outside s3://source-bucket/hookup-kits/" in response.json()["detail"]


def test_only_the_key_the_use_cases_own_stage_stack_outputs_and_the_signed_kit_names_is_described(world):
    (outputs,) = world["stacks"].stacks.values()
    outputs[1] = {"OutputKey": "UseCaseKeyArn", "OutputValue": USE_CASE_KEY.replace("4444", "5555")}
    world["kms"].fail = AssertionError("no KMS call may happen")
    response = world["client"].get(PACKAGE)
    assert response.status_code == 409 and "is not the signed kit's" in response.json()["detail"]
    world["stacks"].stacks.clear()  # before the stage stack exists there is no key to show
    assert world["client"].get(PACKAGE).json()["keys"] == []


def test_the_reader_is_unconfigured_without_the_source_bucket():
    from aigp_console_api.build_package import reader_from_environment

    machine = f"arn:aws:states:us-west-2:{ACCOUNT}:stateMachine:aigp-np-hookup"
    assert reader_from_environment({"AIGP_HOOKUP_STATE_MACHINE_ARN": machine}) is None
