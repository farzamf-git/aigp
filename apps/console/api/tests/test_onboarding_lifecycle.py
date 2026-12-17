"""State, authority and recovery tests; all provider outcomes here are controlled."""

from __future__ import annotations

import asyncio
import hashlib
from concurrent.futures import ThreadPoolExecutor
from datetime import UTC, datetime, timedelta

import pytest
from fastapi import HTTPException
from fastapi.testclient import TestClient
from pydantic import ValidationError

from agentic_harness.shared.contracts import ImmutableSchema
from aigp_console_api.auth import DevelopmentPrincipalResolver
from aigp_console_api.onboarding.executor import (
    Completed,
    OnboardingExecutor,
    RegisteredEffect,
    Started,
    Uncertain,
)
from aigp_console_api.onboarding.routes import register_onboarding_routes
from aigp_console_api.onboarding.service import OnboardingService, actor, header
from aigp_console_api.onboarding_contracts import (
    AllocationPayload,
    AllocationPolicy,
    ApplyPayload,
    ApprovalPayload,
    ArtifactRef,
    BootstrapInputBundleRef,
    CompensationPolicy,
    EffectPayloadRef,
    EffectPrecondition,
    ExecutionGrantRef,
    MutationEnvelope,
    PlanCreatePayload,
    PlannedEffect,
    PlanPreview,
    ReadSetSubject,
    SourceBinding,
    VerificationRecord,
    canonical_bytes,
    content_digest,
)
from aigp_console_api.onboarding_repository import (
    DynamoOnboardingRepository,
    MemoryOnboardingRepository,
    ScopedCursor,
    Write,
)

SCOPE = "application-environment:controlled"
DIGEST = "sha256:" + "1" * 64


def principal(actions="*", scopes="*", subject="controlled-operator"):
    """A development principal with the given actions, scopes and subject."""
    return asyncio.run(DevelopmentPrincipalResolver()(actions=actions, scopes=scopes, subject=subject))


def second_approver(user):
    """The same grants under another subject: separation of duties refuses the preparer as approver."""
    from dataclasses import replace
    return replace(user, identity=user.identity.model_copy(update={"subject_key": user.identity.subject_key + "-approver"}))


def envelope(model, payload, *, revision=0, subject=None):
    """A versioned mutation envelope around the payload."""
    return MutationEnvelope[model](schema_version="aigp.onboarding.v1",
                                  expected_revision=revision, subject_ref=subject, payload=payload)


def policy():
    """The allocation policy for the controlled organisation."""
    return AllocationPolicy(
        policy_ref="policy:controlled", organisation_ref="organisation:controlled",
        environment="environment:controlled", security_domain_ref="security-domain:local",
        permitted_owner_refs=("owner:controlled",), permitted_repository_refs=("repository:controlled",),
        permitted_data_classification_refs=("classification:synthetic",),
        platform_baseline_ref="control:controlled", platform_baseline_version=1,
        platform_baseline_digest=DIGEST, source_policy_ref="source-policy:controlled",
        application_ref="application:controlled", scope_ref=SCOPE,
    )


def allocation():
    """An allocation request for the controlled application."""
    return envelope(AllocationPayload, dict(
        organisation_ref="organisation:controlled", display_name="Controlled application",
        use_case_ref="use-case:controlled", owner_ref="owner:controlled",
        security_domain_ref="security-domain:local", data_classification_ref="classification:synthetic",
        source_repository_ref="repository:controlled", environment_refs=("environment:controlled",),
    ))


def fixture_service(**kwargs):
    """An onboarding service with one allocated application, its repository, user and binding."""
    repo = MemoryOnboardingRepository()
    service = OnboardingService(repo, policies=(policy(),), **kwargs)
    user = principal()
    application = service.allocate(user, "allocate-1", allocation())
    binding = service.resolve_scope(application.application_ref, "environment:controlled", user)
    return service, repo, user, binding


class ControlledPayload(ImmutableSchema):
    """Minimal operation payload with one setting."""
    setting: str


class ControlledAuthority:
    """Fake execution authority that can be revoked."""
    def __init__(self):
        self.revoked = False

    def approve(self, principal, plan, binding):
        """Require controlled:write on the binding scope."""
        principal.require("controlled:write", binding.scope_ref)

    def issue(self, principal, plan, binding, approval, effect_refs):
        """Issue an execution grant for the plan."""
        now = datetime.now(UTC)
        return ExecutionGrantRef(
            **header("grant:" + plan.ref, binding.scope_ref, actor(principal)),
            grant_ref="grant:" + plan.ref, issuer_ref="issuer:controlled",
            approved_plan_ref=plan.ref, approved_plan_digest=plan.plan_digest,
            actor_ref=actor(principal), allowed_effect_refs=effect_refs,
            not_before=now, expires_at=min(now + timedelta(minutes=5), plan.expires_at),
            authorization_evidence_ref="authorization:controlled",
        )

    def authorize(self, grant, plan, effect, binding, *, mutation):
        """Refuse mutations once revoked."""
        if self.revoked and mutation:
            raise HTTPException(403, "Controlled authority was revoked.")


class ControlledAdapter:
    """Fake operation adapter that returns a set start result."""
    def __init__(self, repository, result=None):
        self.repository, self.result, self.starts = repository, result or Completed(), 0

    def start(self, context):
        """Count the start and return the configured result."""
        self.starts += 1
        return self.result

    def poll(self, context, external):
        """Report the effect as completed."""
        return Completed()

    def reconcile(self, context):
        """Report the effect as completed."""
        return Completed()

    def read_back(self, context):
        """Store and return read-back evidence for the effect."""
        content = canonical_bytes({"evidence": "controlled read-back"})
        artifact = ArtifactRef(
            artifact_ref="artifact:" + context.effect.ref, digest="sha256:" + hashlib.sha256(content).hexdigest(),
            media_type="application/json", size_bytes=len(content), schema_ref="schema:controlled-evidence",
            publisher_ref="publisher:controlled",
        )
        self.repository.put_artifact(context.binding.scope_ref, artifact, content)
        now = datetime.now(UTC)
        return (VerificationRecord(
            **header("verification:" + context.effect.ref, context.binding.scope_ref, "verifier:controlled"),
            subject_ref=context.effect.target_binding_ref,
            subject_digest=context.effect.desired_postcondition_digest,
            check_id="controlled-read-back", check_version="1", source="controlled",
            outcome="passed", observed_at=now, expires_at=now + timedelta(minutes=5),
            evidence_artifact=artifact, coverage="Controlled adapter only",
        ),)


def prepared_operation(*, adapter_result=None, dispatcher=None, effect_count=1):
    """A planned and approved controlled operation, ready to execute."""
    authority = ControlledAuthority()
    service, repo, user, binding = fixture_service(authority=authority, dispatcher=dispatcher)
    content = canonical_bytes({"setting": "reviewed"})
    artifact = ArtifactRef(
        artifact_ref="artifact:controlled-payload", digest="sha256:" + hashlib.sha256(content).hexdigest(),
        media_type="application/json", size_bytes=len(content), schema_ref="schema:controlled",
        publisher_ref="publisher:controlled",
    )
    repo.put_artifact(SCOPE, artifact, content)
    adapter = ControlledAdapter(repo, adapter_result)
    service.adapters["controlled-write"] = RegisteredEffect(
        owner="controlled", adapter_ref="adapter:controlled", adapter_version="1",
        actions=frozenset({"controlled:write"}), payload_model=ControlledPayload, adapter=adapter,
        ownership_validator=lambda effect, binding: None,
        target_identity_resolver=lambda effect, binding: "controlled-provider/account/resource/owned-entry",
        purposes=frozenset({"bootstrap"}),
    )
    effect = PlannedEffect(
        effect_id="owned-setting", owner="controlled", adapter_ref="adapter:controlled",
        adapter_version="1", action="controlled:write", target_binding_ref="target:controlled",
        payload=EffectPayloadRef(kind="controlled-write", owner_schema_ref="schema:controlled",
                                owner_schema_version="1", input_artifact=artifact),
        precondition=EffectPrecondition(ownership_receipt_ref="ownership:controlled",
                                       required_grant_actions=("controlled:write",), target_epoch=0,
                                       conflict_policy_ref="conflict:controlled"),
        desired_postcondition_digest=content_digest({"setting": "reviewed"}),
    )
    service.planners["bootstrap"] = lambda *_: PlanPreview(
        read_set=(ReadSetSubject(subject_ref=binding.ref, subject_kind="environment-binding",
                                 logical_revision=binding.revision, observed_at=datetime.now(UTC),
                                 invalidation_rule_ref="rule:exact-revision"),),
        effects=tuple(effect.model_copy(update={"effect_id": f"owned-setting-{index}"})
                      for index in range(effect_count)) if effect_count != 1 else (effect,),
        compensation_policy=CompensationPolicy(
            mode="separately_approved", expected_postcondition_rule_ref="rule:owned-postimage"),
    )
    subject = BootstrapInputBundleRef(
        kind="bootstrap-input-bundle", input_artifact=artifact,
        approved_source_binding=SourceBinding(repository_ref="repository:controlled",
                                               revision="controlled-source", source_artifact=artifact,
                                               source_policy_ref="source-policy:controlled",
                                               sdk_release_ref="sdk:controlled"),
        quarantine_policy_ref="policy:quarantine",
    )
    projection = service.create_plan(binding, user, "plan-1", envelope(
        PlanCreatePayload, dict(purpose="bootstrap", subject=subject)))
    projection = service.approve(binding, projection["plan"].ref, second_approver(user), "approve-1", envelope(
        ApprovalPayload, dict(plan_digest=projection["plan"].plan_digest, decision="approve",
                              reason_code="controlled_review"),
        revision=projection["status"].revision, subject=projection["status"].ref))
    command = envelope(ApplyPayload, dict(plan_digest=projection["plan"].plan_digest,
                                         approval_ref=projection["status"].approval_ref),
                       revision=projection["status"].revision, subject=projection["status"].ref)
    operation = service.apply(binding, projection["plan"].ref, user, "apply-1", command)
    return service, repo, user, binding, operation, adapter, authority, command


def test_allocation_is_scoped_idempotent_and_quarantined():
    service, repo, user, binding = fixture_service()
    first = service.allocate(user, "allocate-1", allocation())
    assert service.allocate(user, "allocate-1", allocation()) == first
    assert service.summary(binding)["admission"].state == "quarantined"
    assert service.summary(binding)["ordinary_traffic_verified"] is False
    changed = allocation().model_copy(update={"payload": allocation().payload.model_copy(
        update={"display_name": "Changed"})})
    with pytest.raises(HTTPException) as error:
        service.allocate(user, "allocate-1", changed)
    assert error.value.status_code == 409
    with pytest.raises(HTTPException) as error:
        service.resolve_scope(first.application_ref, binding.environment, principal(scopes="scope:other"))
    assert error.value.status_code == 403


def test_unapproved_source_or_unconfigured_policy_never_allocates():
    user = principal()
    service = OnboardingService(MemoryOnboardingRepository())
    with pytest.raises(HTTPException) as error:
        service.allocate(user, "allocate", allocation())
    assert error.value.status_code == 503
    service, repo, user, binding = fixture_service()
    bad = allocation().model_copy(update={"payload": allocation().payload.model_copy(
        update={"source_repository_ref": "repository:foreign"})})
    with pytest.raises(HTTPException) as error:
        service.allocate(user, "different-key", bad)
    assert error.value.status_code == 403


@pytest.mark.parametrize("value", [True, "1", 1.0, -1])
def test_new_revision_does_not_coerce_policy(value):
    with pytest.raises(ValidationError):
        envelope(AllocationPayload, allocation().payload, revision=value)


def test_nested_unknown_and_purpose_mismatch():
    raw = allocation().model_dump(mode="json")
    raw["payload"]["provider_credentials"] = "forbidden"
    with pytest.raises(ValidationError):
        MutationEnvelope[AllocationPayload].model_validate(raw)
    service, *_ = prepared_operation()
    plan = service.repository.list(SCOPE, "plan", __import__(
        "aigp_console_api.onboarding_contracts", fromlist=["OnboardingPlan"]).OnboardingPlan)[0]
    raw = plan.model_dump(mode="json")
    raw["purpose"] = "activation"
    with pytest.raises(ValidationError):
        type(plan).model_validate(raw)


def test_atomic_conditional_race_commits_one_command():
    service, repo, user, binding = fixture_service()
    original = binding
    from aigp_console_api.onboarding_contracts import changed
    def update(index):
        try:
            updated = changed(original, "actor:controlled", source_policy_ref=f"policy:{index}")
            repo.transaction((Write(SCOPE, "binding", original.ref, updated, original.revision),))
            return True
        except HTTPException:
            return False
    with ThreadPoolExecutor(max_workers=2) as pool:
        assert sum(pool.map(update, (1, 2))) == 1
    assert repo.get(SCOPE, "binding", original.ref, type(original)).revision == 2


def test_apply_acceptance_survives_dispatch_failure_and_retries_one_operation():
    def broken(*args, **kwargs):
        raise RuntimeError("Controlled transport outage")
    service, repo, user, binding, operation, adapter, authority, command = prepared_operation(dispatcher=broken)
    assert service.apply(binding, operation.plan_ref, user, "apply-1", command).ref == operation.ref
    assert operation.state == "queued"
    assert adapter.starts == 0
    from aigp_console_api.onboarding_contracts import DispatchOutbox
    assert not repo.get(SCOPE, "outbox", "outbox:" + operation.ref, DispatchOutbox).delivered


def test_effect_dispatch_is_verified_once_and_terminal_delivery_is_idempotent():
    service, repo, user, binding, operation, adapter, authority, command = prepared_operation()
    executor = OnboardingExecutor(service)
    result = executor.run(SCOPE, operation.ref)
    assert result.state == "succeeded"
    assert executor.run(SCOPE, operation.ref).ref == operation.ref
    assert adapter.starts == 1
    projection = service.plan_projection(binding, operation.plan_ref)
    assert projection["status"].state == "completed"
    assert service.summary(binding)["admission"].state == "quarantined"


def test_unknown_write_cannot_replay_and_reconciles_original_target():
    service, repo, user, binding, operation, adapter, authority, command = prepared_operation(
        adapter_result=Uncertain("controlled_reply_lost"))
    executor = OnboardingExecutor(service)
    result = executor.run(SCOPE, operation.ref)
    assert result.state == "reconciliation_required"
    with pytest.raises(HTTPException):
        executor.run(SCOPE, operation.ref)
    assert adapter.starts == 1
    result = executor.reconcile(SCOPE, operation.ref, expected_revision=result.revision)
    assert result.state == "succeeded"
    assert adapter.starts == 1


def test_long_provider_handle_is_polled_without_start_replay():
    service, repo, user, binding, operation, adapter, authority, command = prepared_operation(
        adapter_result=Started("native-operation:controlled", "profile:controlled", "poll:controlled"))
    executor = OnboardingExecutor(service)
    result = executor.run(SCOPE, operation.ref)
    assert result.state == "waiting_provider"
    result = executor.reconcile(SCOPE, operation.ref, expected_revision=result.revision, mode="resume_polling")
    assert result.state == "succeeded"
    assert adapter.starts == 1


def test_current_authority_revoked_after_queue_blocks_provider():
    service, repo, user, binding, operation, adapter, authority, command = prepared_operation()
    authority.revoked = True
    result = OnboardingExecutor(service).run(SCOPE, operation.ref)
    assert result.state == "failed"
    assert adapter.starts == 0


def test_scoped_cursor_rejects_foreign_scope_filter_and_tamper():
    cursor = ScopedCursor(b"controlled-signing-key-that-is-long-enough")
    token = cursor.encode(scope=SCOPE, kind="draft", filter_digest=DIGEST, after="draft:2")
    assert cursor.decode(token, scope=SCOPE, kind="draft", filter_digest=DIGEST) == "draft:2"
    for kwargs in [dict(scope="foreign", kind="draft", filter_digest=DIGEST),
                   dict(scope=SCOPE, kind="plan", filter_digest=DIGEST)]:
        with pytest.raises(HTTPException):
            cursor.decode(token, **kwargs)
    with pytest.raises(HTTPException):
        cursor.decode(token[:-2] + "AB", scope=SCOPE, kind="draft", filter_digest=DIGEST)


def test_real_dynamo_adapter_uses_exact_scoped_keys_and_atomic_conditions():
    class Client:
        def transact_write_items(self, **kwargs):
            self.transaction = kwargs
        def get_item(self, **kwargs):
            self.get = kwargs
            return {}
        def query(self, **kwargs):
            self.query_request = kwargs
            return {"Items": []}
    client = Client()
    repo = DynamoOnboardingRepository("controlled-table", client=client)
    _, _, _, binding = fixture_service()
    repo.transaction((Write(SCOPE, "binding", binding.ref, binding, 1),))
    put = client.transaction["TransactItems"][0]["Put"]
    assert put["ConditionExpression"] == "#revision = :expected"
    assert put["ExpressionAttributeValues"][":expected"] == {"N": "1"}
    assert put["Item"]["pk"]["S"].startswith("ONBOARDING#")
    repo.get(SCOPE, "binding", binding.ref, type(binding))
    repo.page(SCOPE, "binding", type(binding), limit=25)
    assert client.get["ConsistentRead"] is True
    assert "FilterExpression" not in client.query_request


def test_http_allocation_and_duplicate_keys_are_bounded():
    from fastapi import FastAPI
    service, repo, user, binding = fixture_service()
    app = FastAPI()
    register_onboarding_routes(app, service)
    client = TestClient(app)
    response = client.get("/v1/onboarding/allocation-policies")
    assert response.status_code == 200
    assert response.json()["items"][0]["organisation_ref"] == "organisation:controlled"
    response = client.post("/v1/onboarding/applications", headers={"Idempotency-Key": "different"},
                           content='{"schema_version":"aigp.onboarding.v1","schema_version":"bad"}')
    assert response.status_code == 422
    assert "invalid_json" in response.text


def test_idempotency_replays_original_accepted_operation_after_completion():
    service, repo, user, binding, operation, adapter, authority, command = prepared_operation()
    assert OnboardingExecutor(service).run(SCOPE, operation.ref).state == "succeeded"
    replay = service.apply(binding, operation.plan_ref, user, "apply-1", command)
    assert replay == operation
    assert replay.state == "queued"
    assert adapter.starts == 1


def test_read_recovery_uses_current_independent_authority_after_mutation_expiry():
    from aigp_console_api.onboarding_contracts import changed

    service, repo, user, binding, operation, adapter, authority, _ = prepared_operation(
        adapter_result=Uncertain("controlled_timeout"))
    unresolved = OnboardingExecutor(service).run(SCOPE, operation.ref)
    grant = repo.get(SCOPE, "grant", operation.execution_grant_ref, ExecutionGrantRef)
    now = datetime.now(UTC)
    expired = changed(grant, "controlled", not_before=now - timedelta(minutes=10),
                      expires_at=now - timedelta(minutes=1), revocation_status="revoked")
    repo.replace(SCOPE, "grant", grant.ref, expired, grant.revision)
    authority.revoked = True
    recovered = OnboardingExecutor(service).reconcile(
        SCOPE, operation.ref, expected_revision=unresolved.revision)
    assert recovered.state == "succeeded"
    assert adapter.starts == 1


def test_expired_mutation_grant_fails_before_first_dispatch():
    from aigp_console_api.onboarding_contracts import changed

    service, repo, user, binding, operation, adapter, authority, _ = prepared_operation()
    grant = repo.get(SCOPE, "grant", operation.execution_grant_ref, ExecutionGrantRef)
    now = datetime.now(UTC)
    expired = changed(grant, "controlled", not_before=now - timedelta(minutes=10),
                      expires_at=now - timedelta(minutes=1))
    repo.replace(SCOPE, "grant", grant.ref, expired, grant.revision)
    result = OnboardingExecutor(service).run(SCOPE, operation.ref)
    assert result.state == "failed"
    assert adapter.starts == 0


def test_active_admission_is_not_green_with_missing_stale_or_wrong_generation_proof():
    from aigp_console_api.onboarding_contracts import ApplicationAdmission, changed

    service, repo, user, binding, operation, adapter, authority, _ = prepared_operation()
    finished = OnboardingExecutor(service).run(SCOPE, operation.ref)
    effect = service.operation_projection(binding, finished.ref)["effects"][0]
    admission = repo.get(SCOPE, "admission", binding.admission_ref, ApplicationAdmission)
    active = changed(admission, "controlled", state="active", observed_generation=1,
                     verification_refs=effect.verification_refs)
    repo.replace(SCOPE, "admission", active.ref, active, admission.revision)
    assert service.summary(binding)["conditions"][0].status == "True"
    assert service.summary(binding)["ordinary_traffic_verified"]
    updated_binding = service.replace_binding_intent(
        binding, actor_ref="owner:controlled",
        changes={"application_baseline_digest": "sha256:" + "2" * 64})
    assert updated_binding.desired_generation == 2
    assert service.summary(updated_binding)["conditions"][0].reason_code == "desired_generation_unobserved"
    assert not service.summary(updated_binding)["ordinary_traffic_verified"]
    proof = repo.get(SCOPE, "verification", effect.verification_refs[0], VerificationRecord)
    stale = changed(proof, "controlled", observed_at=datetime.now(UTC) - timedelta(hours=1),
                    expires_at=datetime.now(UTC) - timedelta(minutes=1))
    repo.replace(SCOPE, "verification", proof.ref, stale, proof.revision)
    assert service.summary(binding)["conditions"][0].reason_code == "activation_evidence_stale"
    assert not service.summary(binding)["ordinary_traffic_verified"]


def test_generation_changes_only_when_trusted_desired_binding_changes():
    service, repo, user, binding = fixture_service()
    unchanged = service.replace_binding_intent(
        binding, actor_ref="owner:controlled", changes={"source_policy_ref": binding.source_policy_ref})
    assert unchanged == binding
    with pytest.raises(HTTPException):
        service.replace_binding_intent(binding, actor_ref="owner:controlled",
                                       changes={"desired_generation": 99})
    with pytest.raises(HTTPException):
        service.replace_binding_intent(binding, actor_ref="owner:controlled",
                                       changes={"application_ref": "application:foreign"})


def test_retirement_requires_independent_finalization_not_descriptor_ownership():
    from aigp_console_api.onboarding_contracts import RetirementSubjectRef

    service, repo, user, binding, operation, adapter, authority, _ = prepared_operation()
    plan = service.plan_projection(binding, operation.plan_ref)["plan"]
    subject = RetirementSubjectRef(
        kind="retirement-subject", environment_binding_ref=binding.ref,
        environment_binding_revision=binding.revision, owned_inventory=plan.subject.input_artifact,
        drain_policy_ref="policy:drain", financial_reconciliation_policy_ref="policy:finance",
        retention_policy_ref="policy:retention")
    with pytest.raises(HTTPException) as error:
        service.check_retirement_readiness(subject, binding)
    assert error.value.detail["code"] == "retirement_readiness_unavailable"


def test_destructive_adapter_cannot_bypass_explicit_reviewed_removal_flag():
    from dataclasses import replace

    service, repo, user, binding, operation, adapter, authority, _ = prepared_operation()
    service.adapters["controlled-write"] = replace(service.adapters["controlled-write"], destructive=True)
    plan = service.plan_projection(binding, operation.plan_ref)["plan"]
    with pytest.raises(HTTPException) as error:
        service.check_plan(plan, binding)
    assert error.value.status_code == 409
    assert adapter.starts == 0


def test_reconcile_outbox_retries_original_sealed_continuation_only():
    from aigp_console_api.onboarding_contracts import ReconcilePayload, ReconciliationOutbox

    delivered = []

    def dispatch(scope, operation, **kwargs):
        delivered.append((scope, operation, kwargs))
        if len(delivered) == 2:
            raise RuntimeError("controlled delivery failure")

    service, repo, user, binding, operation, adapter, authority, _ = prepared_operation(
        adapter_result=Uncertain("controlled_timeout"), dispatcher=dispatch)
    unresolved = OnboardingExecutor(service).run(SCOPE, operation.ref)
    command = envelope(ReconcilePayload, {"mode": "read_back_only"},
                       revision=unresolved.revision, subject=unresolved.ref)
    service.reconcile(binding, unresolved.ref, user, "read-reconcile-1", command)
    outbox = repo.list(SCOPE, "reconcile-outbox", ReconciliationOutbox)[0]
    assert not outbox.delivered and outbox.attempts == 1
    service.reconcile(binding, unresolved.ref, user, "read-reconcile-1", command)
    assert delivered[-1][2] == delivered[-2][2]
    assert delivered[-1][2]["expected_revision"] == unresolved.revision
    assert repo.get(SCOPE, "reconcile-outbox", outbox.ref, ReconciliationOutbox).delivered
    assert adapter.starts == 1


def test_dynamo_large_metadata_is_artifact_backed_and_verified_on_read():
    from aigp_console_api.onboarding_contracts import CommandResult

    class Artifacts:
        def __init__(self):
            self.contents = {}
        def put(self, scope, artifact, content):
            self.contents[(scope, artifact.artifact_ref)] = content
        def get(self, scope, artifact):
            return self.contents[(scope, artifact.artifact_ref)]

    class Client:
        def transact_write_items(self, **kwargs):
            self.item = kwargs["TransactItems"][0]["Put"]["Item"]
        def get_item(self, **kwargs):
            return {"Item": self.item}
        def query(self, **kwargs):
            return {"Items": [self.item]}

    store, client = Artifacts(), Client()
    repo = DynamoOnboardingRepository("controlled-table", client=client, artifact_store=store)
    result = CommandResult(
        **header("command:large", SCOPE, "controlled"), action="controlled:read",
        actor_ref="controlled", request_digest=DIGEST, result_kind="large",
        result_ref="controlled:result", result_json='{"value":"' + "x" * (32 * 1024 - 20) + '"}')
    repo.insert(SCOPE, "command", result.ref, result)
    assert "record_artifact" in client.item and "document" not in client.item
    assert repo.get(SCOPE, "command", result.ref, CommandResult) == result
    assert repo.page(SCOPE, "command", CommandResult)[0] == [result]
    artifact = ArtifactRef.model_validate_json(client.item["record_artifact"]["S"])
    store.contents[(SCOPE, artifact.artifact_ref)] = b"tampered"
    with pytest.raises(HTTPException) as error:
        repo.get(SCOPE, "command", result.ref, CommandResult)
    assert error.value.status_code == 409


def test_dynamo_throttling_is_unavailable_and_conditional_failure_is_conflict():
    class NativeFailure(Exception):
        def __init__(self, reasons):
            self.response = {"Error": {"Code": "TransactionCanceledException"},
                             "CancellationReasons": reasons}

    class Client:
        def __init__(self, reasons):
            self.reasons = reasons
        def transact_write_items(self, **kwargs):
            raise NativeFailure(self.reasons)

    _, _, _, binding = fixture_service()
    for reason, expected in (("ProvisionedThroughputExceeded", 503), ("ConditionalCheckFailed", 409)):
        repo = DynamoOnboardingRepository("controlled-table", client=Client([{"Code": reason}]))
        with pytest.raises(HTTPException) as error:
            repo.replace(SCOPE, "binding", binding.ref, binding, binding.revision)
        assert error.value.status_code == expected


def test_artifact_creation_preserves_trusted_bucket_encryption_and_immutable_write():
    from aigp_console_api.onboarding_repository import S3OnboardingArtifactStore

    class Client:
        def put_object(self, **kwargs):
            self.request = kwargs

    content = b'{"controlled":true}'
    artifact = ArtifactRef(
        artifact_ref="artifact:encrypted", digest="sha256:" + hashlib.sha256(content).hexdigest(),
        media_type="application/json", size_bytes=len(content), schema_ref="schema:controlled",
        publisher_ref="publisher:controlled",
    )
    client = Client()
    store = S3OnboardingArtifactStore("controlled-cmk-default-bucket", client=client)
    store.put(SCOPE, artifact, content)
    assert client.request["IfNoneMatch"] == "*"
    assert client.request["Bucket"] == "controlled-cmk-default-bucket"
    assert client.request["Key"] == store.key(SCOPE, artifact)
    assert client.request["Metadata"]["sha256"] == artifact.digest.removeprefix("sha256:")
    assert "ServerSideEncryption" not in client.request and "SSEKMSKeyId" not in client.request
    assert store.key("scope:other", artifact) != client.request["Key"]
    with pytest.raises(HTTPException):
        store.put(SCOPE, artifact, b"tampered")
    assert client.request["Body"] == content


def test_planning_cannot_use_foreign_binding_with_matching_revision():
    service, repo, user, binding = fixture_service()
    with pytest.raises(HTTPException) as error:
        service.assert_read_set(binding, (ReadSetSubject(
            subject_ref="environment-binding:foreign", subject_kind="environment-binding",
            logical_revision=binding.revision, observed_at=datetime.now(UTC),
            invalidation_rule_ref="rule:exact-revision"),))
    assert error.value.detail["code"] == "read_set_scope_mismatch"


def test_generation_and_status_are_server_owned_in_allocation_envelope():
    raw = allocation().model_dump(mode="json")
    raw["payload"]["desired_generation"] = 9
    raw["payload"]["observed_generation"] = 9
    raw["payload"]["state"] = "active"
    with pytest.raises(ValidationError):
        MutationEnvelope[AllocationPayload].model_validate(raw)


def test_accepted_job_and_command_bindings_are_durable_and_transition_together():
    from aigp_console_api.onboarding_contracts import OnboardingJob, changed

    service, repo, user, binding, operation, adapter, authority, _ = prepared_operation()
    job = repo.get(SCOPE, "job", operation.job_ref, OnboardingJob)
    assert job.operation_ref == operation.ref and job.state == "queued"
    finished = OnboardingExecutor(service).run(SCOPE, operation.ref)
    assert repo.get(SCOPE, "job", job.ref, OnboardingJob).state == finished.state == "succeeded"
    tampered = changed(finished, "controlled", requested_by_ref="principal:foreign")
    repo.replace(SCOPE, "operation", operation.ref, tampered, finished.revision)
    with pytest.raises(HTTPException):
        OnboardingExecutor(service).run(SCOPE, operation.ref)
    assert adapter.starts == 1


def test_current_authority_is_rechecked_after_intent_cas_before_native_dispatch():
    from aigp_console_api.onboarding.executor import TARGET_SCOPE

    service, repo, user, binding, operation, adapter, authority, _ = prepared_operation()
    original_transaction = repo.transaction

    def transaction(writes):
        original_transaction(writes)
        if any(write.kind == "effect" and write.expected_revision is None for write in writes):
            authority.revoked = True

    repo.transaction = transaction
    result = OnboardingExecutor(service).run(SCOPE, operation.ref)
    assert result.state == "failed"
    assert result.failure_code == "authority_changed_before_dispatch"
    assert adapter.starts == 0
    fence = next(value for (scope, kind, ref), value in repo.records.items()
                 if scope == TARGET_SCOPE and kind == "target")
    assert b'"unresolved":false' in fence
def test_retirement_queries_authoritative_work_even_when_client_omits_it():
    from aigp_console_api.onboarding_contracts import RetirementReadiness, RetirementSubjectRef

    service, repo, user, binding, operation, adapter, authority, _ = prepared_operation()
    plan = service.plan_projection(binding, operation.plan_ref)["plan"]
    artifact = plan.subject.input_artifact
    now = datetime.now(UTC)
    proof_refs = {}
    for check_id in ("workflow-drain", "human-work-drain", "financial-reconciliation",
                     "retention-policy", "owned-inventory"):
        proof = VerificationRecord(
            **header("verification:retirement:" + check_id, SCOPE, "verifier:controlled"),
            subject_ref=binding.ref, subject_digest=artifact.digest, check_id=check_id,
            check_version="1", source="controlled", outcome="passed", observed_at=now,
            expires_at=now + timedelta(minutes=5), evidence_artifact=artifact,
            coverage="Controlled retirement finalization only")
        repo.insert(SCOPE, "verification", proof.ref, proof)
        proof_refs[check_id] = proof.ref
    readiness = RetirementReadiness(
        **header("retirement-readiness:controlled", SCOPE, "verifier:controlled"),
        environment_binding_ref=binding.ref, environment_binding_revision=binding.revision,
        desired_generation=binding.desired_generation, owned_inventory_digest=artifact.digest,
        workflow_drain_verification_ref=proof_refs["workflow-drain"],
        human_work_verification_ref=proof_refs["human-work-drain"],
        financial_reconciliation_verification_ref=proof_refs["financial-reconciliation"],
        retention_verification_ref=proof_refs["retention-policy"],
        owned_inventory_verification_ref=proof_refs["owned-inventory"])
    repo.insert(SCOPE, "retirement-readiness", readiness.ref, readiness)
    subject = RetirementSubjectRef(
        kind="retirement-subject", environment_binding_ref=binding.ref,
        environment_binding_revision=binding.revision, owned_inventory=artifact,
        drain_policy_ref="policy:drain", financial_reconciliation_policy_ref="policy:finance",
        retention_policy_ref="policy:retention", readiness_ref=readiness.ref,
        outstanding_operation_refs=())
    with pytest.raises(HTTPException) as error:
        service.check_retirement_readiness(subject, binding)
    assert error.value.detail["code"] == "retirement_outstanding_operation"
    OnboardingExecutor(service).run(SCOPE, operation.ref)
    service.check_retirement_readiness(subject, binding)


def test_wildcard_actions_do_not_override_trusted_security_domain():
    from dataclasses import replace

    service, repo, user, binding = fixture_service()
    foreign = replace(user, identity=user.identity.model_copy(
        update={"security_domain_id": "security-domain:foreign"}))
    with pytest.raises(HTTPException) as error:
        service.resolve_scope(binding.application_ref, binding.environment, foreign)
    assert error.value.status_code == 403
    with pytest.raises(HTTPException):
        service.allocate(foreign, "foreign-allocation", allocation())


def test_allocated_scope_projection_separates_canonical_coordinates_from_authority(monkeypatch):
    from dataclasses import replace

    from aigp_console_api.auth import resolve_principal
    from aigp_console_api.main import create_app
    from aigp_console_api.onboarding import service as service_module
    from aigp_console_api.state import ConsoleState

    service, repo, user, binding = fixture_service()
    monkeypatch.setattr(service_module, "service_from_environment", lambda state: service)
    app = create_app(ConsoleState())
    allowed = replace(user, actions=frozenset({"temporal:read"}), scope_refs=frozenset({SCOPE}),
                      action_scope_refs={"temporal:read": frozenset({SCOPE})})
    app.dependency_overrides[resolve_principal] = lambda: allowed
    response = TestClient(app).get("/v1/scopes")
    assert response.status_code == 200
    assert response.json()[0]["safe_ref"] == SCOPE
    assert response.json()[0]["application_ref"] == binding.application_ref
    assert response.json()[0]["environment_ref"] == binding.environment
    denied = replace(allowed, action_scope_refs={"temporal:read": frozenset({"scope:foreign"})})
    app.dependency_overrides[resolve_principal] = lambda: denied
    assert TestClient(app).get("/v1/scopes").json() == []


def test_organisation_only_allocator_can_load_empty_scope_workspace(monkeypatch):
    from dataclasses import replace

    from aigp_console_api.auth import resolve_principal
    from aigp_console_api.main import create_app
    from aigp_console_api.onboarding import service as service_module
    from aigp_console_api.state import ConsoleState

    service, repo, user, binding = fixture_service()
    monkeypatch.setattr(service_module, "service_from_environment", lambda state: service)
    app = create_app(ConsoleState())
    organisation = policy().organisation_ref
    allocator = replace(user, actions=frozenset({"onboarding:allocate"}),
                        scope_refs=frozenset({organisation}),
                        action_scope_refs={"onboarding:allocate": frozenset({organisation})})
    app.dependency_overrides[resolve_principal] = lambda: allocator
    client = TestClient(app)
    assert client.get("/v1/scopes").status_code == 200
    assert client.get("/v1/scopes").json() == []
    assert client.get("/v1/onboarding/allocation-policies").json()["items"][0]["policy_ref"] == policy().policy_ref
    assert client.get(f"/v1/onboarding/applications/{binding.application_ref}/environments/{binding.environment}").status_code == 403
    denied = replace(allocator, action_scope_refs={"onboarding:allocate": frozenset({"organisation:foreign"})})
    app.dependency_overrides[resolve_principal] = lambda: denied
    assert client.get("/v1/scopes").status_code == 403


def test_organisation_directory_and_policy_projection_never_borrow_other_domain_metadata(monkeypatch):
    from dataclasses import replace

    from aigp_console_api.auth import resolve_principal
    from aigp_console_api.main import create_app
    from aigp_console_api.onboarding import service as service_module
    from aigp_console_api.onboarding_contracts import ApplicationRegistration
    from aigp_console_api.state import ConsoleState

    service, repo, user, binding = fixture_service()
    organisation = policy().organisation_ref
    original = repo.get(organisation, "application", binding.application_ref, ApplicationRegistration)
    for index in range(105):
        ref = f"application:000-foreign-{index:03}"
        foreign = original.model_copy(update={"ref": ref, "application_ref": ref,
                                              "security_domain_ref": "security-domain:foreign",
                                              "display_name": "Private foreign-domain name"})
        repo.insert(organisation, "application", ref, foreign)
    second_ref = "application:zzz-controlled"
    second = original.model_copy(update={"ref": second_ref, "application_ref": second_ref})
    repo.insert(organisation, "application", second_ref, second)
    foreign_policy = policy().model_copy(update={"policy_ref": "policy:private-foreign",
                                                "security_domain_ref": "security-domain:foreign"})
    service.policies = (foreign_policy, policy())
    monkeypatch.setattr(service_module, "service_from_environment", lambda state: service)
    app = create_app(ConsoleState())
    app.dependency_overrides[resolve_principal] = lambda: user
    client = TestClient(app)
    policies = client.get("/v1/onboarding/allocation-policies").json()
    assert [item["policy_ref"] for item in policies["items"]] == [policy().policy_ref]
    first = client.get("/v1/onboarding/applications", params={"scope_ref": organisation, "limit": 1}).json()
    assert [item["ref"] for item in first["items"]] == [original.ref]
    assert first["next_cursor"] and "Private" not in str(first)
    last = client.get("/v1/onboarding/applications", params={
        "scope_ref": organisation, "limit": 1, "cursor": first["next_cursor"],
    }).json()
    assert [item["ref"] for item in last["items"]] == [second.ref]
    assert last["next_cursor"] is None
    other_domain = replace(user, identity=user.identity.model_copy(
        update={"security_domain_id": "security-domain:foreign"}))
    app.dependency_overrides[resolve_principal] = lambda: other_domain
    reused = client.get("/v1/onboarding/applications", params={
        "scope_ref": organisation, "limit": 1, "cursor": first["next_cursor"],
    })
    assert reused.status_code == 422
    empty_domain = replace(user, identity=user.identity.model_copy(
        update={"security_domain_id": "security-domain:no-records"}))
    app.dependency_overrides[resolve_principal] = lambda: empty_domain
    assert client.get("/v1/onboarding/allocation-policies").json() == {"items": [], "next_cursor": None}
    assert client.get("/v1/onboarding/applications", params={
        "scope_ref": organisation, "limit": 1,
    }).json() == {"items": [], "next_cursor": None}


def test_allocation_scope_ownership_has_one_winner_across_aliases_and_replays_original_reply():
    from threading import Barrier

    from aigp_console_api.onboarding_contracts import ApplicationRegistration, EnvironmentBinding

    repo = MemoryOnboardingRepository()
    alternatives = tuple(policy().model_copy(update={
        "policy_ref": f"policy:alias-{index}", "organisation_ref": f"organisation:alias-{index}",
        "application_ref": f"application:alias-{index}",
    }) for index in range(2))
    service = OnboardingService(repo, policies=alternatives)
    user = principal()
    both_read_empty = Barrier(2)
    original_page = repo.page

    def page(scope, kind, model, **kwargs):
        result = original_page(scope, kind, model, **kwargs)
        if scope == SCOPE and kind == "binding":
            both_read_empty.wait(timeout=5)
        return result

    repo.page = page
    commands = tuple(allocation().model_copy(update={"payload": allocation().payload.model_copy(
        update={"organisation_ref": item.organisation_ref})}) for item in alternatives)

    def allocate(index):
        try:
            return index, service.allocate(user, f"scope-race-{index}", commands[index])
        except HTTPException as error:
            return index, error

    with ThreadPoolExecutor(max_workers=2) as pool:
        results = list(pool.map(allocate, range(2)))
    winners = [(index, value) for index, value in results if not isinstance(value, HTTPException)]
    losers = [(index, value) for index, value in results if isinstance(value, HTTPException)]
    assert len(winners) == len(losers) == 1
    assert losers[0][1].status_code == 409
    repo.page = original_page
    bindings = repo.list(SCOPE, "binding", EnvironmentBinding)
    assert len(bindings) == 1 and bindings[0].application_ref == winners[0][1].application_ref
    winner_index, accepted = winners[0]
    assert service.allocate(user, f"scope-race-{winner_index}", commands[winner_index]) == accepted
    assert repo.list(alternatives[losers[0][0]].organisation_ref, "application", ApplicationRegistration) == []
    with pytest.raises(HTTPException) as reused:
        service.allocate(user, "scope-alias-retry", commands[losers[0][0]])
    assert reused.value.detail["code"] == "allocation_scope_conflict"


def test_fixed_scope_policy_cannot_reuse_a_legacy_binding_key():
    from aigp_console_api.onboarding_contracts import EnvironmentBinding

    service, original, user, binding = fixture_service()
    legacy_repo = MemoryOnboardingRepository()
    legacy_ref = "environment-binding:legacy-random-uuid"
    legacy = binding.model_copy(update={"ref": legacy_ref})
    legacy_repo.insert(SCOPE, "binding", legacy_ref, legacy)
    fresh_service = OnboardingService(legacy_repo, policies=(policy(),))
    with pytest.raises(HTTPException) as rejected:
        fresh_service.allocate(user, "legacy-scope-reuse", allocation())
    assert rejected.value.detail["code"] == "allocation_scope_conflict"
    assert legacy_repo.list(SCOPE, "binding", EnvironmentBinding) == [legacy]


def test_late_verified_provider_completion_is_terminal_without_replaying_or_activating(monkeypatch):
    import sys

    from aigp_console_api.onboarding import executor as executor_module
    from aigp_console_api.onboarding import service as service_module
    from aigp_console_api.onboarding.executor import TARGET_SCOPE
    from aigp_console_api.onboarding_contracts import PlanStatus

    service, repo, user, binding, operation, adapter, authority, _ = prepared_operation(
        adapter_result=Started("provider-operation:controlled", "provider:controlled", "poll:controlled"))
    executor = OnboardingExecutor(service)
    waiting = executor.run(SCOPE, operation.ref)
    assert waiting.state == "waiting_provider"
    plan = service.plan_projection(binding, operation.plan_ref)["plan"]
    later = plan.expires_at + timedelta(minutes=1)

    class Clock(datetime):
        @classmethod
        def now(cls, tz=None):
            return later if tz else later.replace(tzinfo=None)

    monkeypatch.setattr(sys.modules[__name__], "datetime", Clock)
    monkeypatch.setattr(service_module, "datetime", Clock)
    monkeypatch.setattr(executor_module, "datetime", Clock)
    result = executor.reconcile(SCOPE, operation.ref, expected_revision=waiting.revision)
    assert result.state == "failed"
    assert result.failure_code == "verified_effects_require_fresh_plan"
    assert adapter.starts == 1
    assert service.summary(binding)["admission"].state == "quarantined"
    status = repo.get(SCOPE, "plan-status", "plan-status:" + plan.ref, PlanStatus)
    assert status.state == "invalidated"
    assert executor.reconcile(SCOPE, operation.ref, expected_revision=result.revision) == result
    fence = next(value for (scope, kind, ref), value in repo.records.items()
                 if scope == TARGET_SCOPE and kind == "target")
    assert b'"unresolved":false' in fence
    fresh_effect = plan.effects[0].model_copy(update={
        "precondition": plan.effects[0].precondition.model_copy(update={"target_epoch": 1}),
    })
    service.planners["bootstrap"] = lambda *_: PlanPreview(
        read_set=(ReadSetSubject(subject_ref=binding.ref, subject_kind="environment-binding",
                                 logical_revision=binding.revision, observed_at=later,
                                 invalidation_rule_ref="rule:exact-revision"),),
        effects=(fresh_effect,), compensation_policy=plan.compensation_policy,
    )
    fresh = service.create_plan(binding, user, "late-completion-fresh-plan", envelope(
        PlanCreatePayload, {"purpose": "bootstrap", "subject": plan.subject}))
    assert fresh["eligibility"] == "ready" and fresh["plan"].ref != plan.ref
    assert fresh["plan"].expires_at > later
    assert adapter.starts == 1


def _expire_controlled_plan(monkeypatch, plan):
    from aigp_console_api.onboarding import executor as executor_module
    from aigp_console_api.onboarding import service as service_module

    later = plan.expires_at + timedelta(seconds=1)

    class Clock(datetime):
        @classmethod
        def now(cls, tz=None):
            return later if tz else later.replace(tzinfo=None)

    monkeypatch.setattr(executor_module, "datetime", Clock)
    monkeypatch.setattr(service_module, "datetime", Clock)
    return later


def test_expired_pre_intent_attempt_closes_without_effect_or_target_and_needs_new_approval(monkeypatch):
    from aigp_console_api.onboarding.executor import TARGET_SCOPE
    from aigp_console_api.onboarding_contracts import EffectRecord, PlanStatus, TargetFence

    service, repo, user, binding, operation, adapter, _, _ = prepared_operation()
    executor = OnboardingExecutor(service)
    running = executor._update_operation(operation, state="running", reason="controlled_pre_intent")
    plan = service.plan_projection(binding, operation.plan_ref)["plan"]
    original_grant = repo.get(SCOPE, "grant", running.execution_grant_ref, ExecutionGrantRef)
    _expire_controlled_plan(monkeypatch, plan)

    failed = executor.reconcile(SCOPE, running.ref, expected_revision=running.revision)
    assert failed.state == "failed" and failed.failure_code == "expired_without_dispatch"
    assert adapter.starts == 0
    assert repo.list(SCOPE, "effect", EffectRecord) == []
    assert repo.list(TARGET_SCOPE, "target", TargetFence) == []
    assert repo.get(SCOPE, "grant", running.execution_grant_ref, ExecutionGrantRef) == original_grant
    status = repo.get(SCOPE, "plan-status", "plan-status:" + plan.ref, PlanStatus)
    assert status.state == "invalidated" and status.invalidated_reason_code == "expired_without_dispatch"
    assert executor.run(SCOPE, failed.ref) == failed
    assert executor.reconcile(SCOPE, failed.ref, expected_revision=failed.revision) == failed
    assert service.summary(binding)["admission"].state == "quarantined"

    fresh = service.create_plan(binding, user, "fresh-after-undispatched-expiry", envelope(
        PlanCreatePayload, {"purpose": "bootstrap", "subject": plan.subject}))
    assert fresh["plan"].ref != plan.ref and fresh["eligibility"] == "ready"
    with pytest.raises(HTTPException):
        service.apply(binding, fresh["plan"].ref, user, "not-yet-approved", envelope(
            ApplyPayload, {"plan_digest": fresh["plan"].plan_digest,
                           "approval_ref": status.approval_ref},
            revision=fresh["status_revision"], subject=fresh["status"].ref))
    assert adapter.starts == 0


def test_current_pre_intent_attempt_is_not_expired_or_dispatched_by_read_reconcile():
    service, _, _, _, operation, adapter, _, _ = prepared_operation()
    executor = OnboardingExecutor(service)
    running = executor._update_operation(operation, state="running", reason="controlled_pre_intent")
    result = executor.reconcile(SCOPE, running.ref, expected_revision=running.revision)
    assert result.state == "reconciliation_required"
    assert result.failure_code == "new_effect_requires_current_approved_resume"
    assert adapter.starts == 0


def test_oversized_pre_intent_expiry_keeps_reconciliation_atomic(monkeypatch):
    from aigp_console_api.onboarding_contracts import PlanStatus

    service, repo, _, binding, operation, adapter, _, _ = prepared_operation(effect_count=97)
    executor = OnboardingExecutor(service)
    running = executor._update_operation(operation, state="running", reason="controlled_pre_intent")
    plan = service.plan_projection(binding, operation.plan_ref)["plan"]
    _expire_controlled_plan(monkeypatch, plan)
    result = executor.reconcile(SCOPE, running.ref, expected_revision=running.revision)
    assert result.state == "reconciliation_required"
    assert repo.get(SCOPE, "plan-status", "plan-status:" + plan.ref, PlanStatus).state == "applying"
    assert adapter.starts == 0


def test_trusted_continuation_checks_its_own_operation_fence():
    service, _, _, _, operation, adapter, _, _ = prepared_operation()
    executor = OnboardingExecutor(service)
    running = executor._update_operation(operation, state="running", reason="controlled_pre_intent")
    check_plan = service.check_plan
    checks = []

    def record_check(*args, **kwargs):
        checks.append(kwargs.get("current_operation_ref"))
        return check_plan(*args, **kwargs)

    service.check_plan = record_check
    result = executor.continue_approved(SCOPE, running.ref, expected_revision=running.revision)
    assert result.state == "succeeded" and adapter.starts == 1
    assert checks and all(value == running.ref for value in checks)


def test_pre_intent_expiry_rejects_stale_reconciliation_revision(monkeypatch):
    service, _, _, binding, operation, adapter, _, _ = prepared_operation()
    executor = OnboardingExecutor(service)
    running = executor._update_operation(operation, state="running", reason="controlled_pre_intent")
    _expire_controlled_plan(monkeypatch, service.plan_projection(binding, operation.plan_ref)["plan"])
    with pytest.raises(HTTPException) as rejected:
        executor.reconcile(SCOPE, running.ref, expected_revision=operation.revision)
    assert rejected.value.detail["code"] == "continuation_conflict"
    assert adapter.starts == 0


@pytest.mark.parametrize("status_update", [
    {"plan_ref": "plan:unrelated"},
    {"plan_digest": "sha256:" + "f" * 64},
])
def test_pre_intent_expiry_requires_exact_plan_status(monkeypatch, status_update):
    from aigp_console_api.onboarding_contracts import OnboardingOperation, PlanStatus, changed

    service, repo, _, binding, operation, adapter, _, _ = prepared_operation()
    executor = OnboardingExecutor(service)
    running = executor._update_operation(operation, state="running", reason="controlled_pre_intent")
    plan = service.plan_projection(binding, operation.plan_ref)["plan"]
    status = repo.get(SCOPE, "plan-status", "plan-status:" + plan.ref, PlanStatus)
    tampered = changed(status, "controlled", **status_update)
    repo.replace(SCOPE, "plan-status", status.ref, tampered, status.revision)
    _expire_controlled_plan(monkeypatch, plan)
    with pytest.raises(HTTPException):
        executor.reconcile(SCOPE, running.ref, expected_revision=running.revision)
    assert repo.get(SCOPE, "operation", running.ref, OnboardingOperation) == running
    assert repo.get(SCOPE, "plan-status", status.ref, PlanStatus) == tampered
    assert adapter.starts == 0


def test_dispatch_intent_loses_to_atomic_expired_pre_intent_closure(monkeypatch):
    from aigp_console_api.onboarding_contracts import EffectRecord, OnboardingOperation
    from aigp_console_api.onboarding_repository import Check

    service, repo, _, binding, operation, adapter, _, _ = prepared_operation()
    executor = OnboardingExecutor(service)
    plan = service.plan_projection(binding, operation.plan_ref)["plan"]
    transaction = repo.transaction
    intercepted = False

    def race(writes):
        nonlocal intercepted
        if not intercepted and any(isinstance(write, Check) and write.kind == "operation"
                                   for write in writes):
            intercepted = True
            current = repo.get(SCOPE, "operation", operation.ref, OnboardingOperation)
            _expire_controlled_plan(monkeypatch, plan)
            closed = executor.reconcile(SCOPE, current.ref, expected_revision=current.revision)
            assert closed.failure_code == "expired_without_dispatch"
        return transaction(writes)

    repo.transaction = race
    with pytest.raises(HTTPException) as rejected:
        executor.run(SCOPE, operation.ref)
    assert rejected.value.detail["code"] == "revision_conflict"
    assert adapter.starts == 0
    assert repo.list(SCOPE, "effect", EffectRecord) == []


def test_expired_pre_intent_closure_loses_to_concurrent_dispatch_intent(monkeypatch):
    from aigp_console_api.onboarding_contracts import EffectRecord, OnboardingOperation, PlanStatus
    from aigp_console_api.onboarding_repository import Check

    service, repo, _, binding, operation, adapter, _, _ = prepared_operation()
    executor = OnboardingExecutor(service)
    running = executor._update_operation(operation, state="running", reason="controlled_pre_intent")
    plan = service.plan_projection(binding, operation.plan_ref)["plan"]
    _expire_controlled_plan(monkeypatch, plan)
    transaction = repo.transaction
    intercepted = False

    def race(writes):
        nonlocal intercepted
        if not intercepted and any(isinstance(write, Check) and write.kind == "effect"
                                   for write in writes):
            intercepted = True
            planned = plan.effects[0]
            intent = EffectRecord(
                **header(running.effect_refs[0], SCOPE, "service:controlled"),
                operation_ref=running.ref, **planned.model_dump(exclude={"payload"}),
                target_epoch=1, state="dispatching",
            )
            transaction((Check(SCOPE, "operation", running.ref, running.revision),
                         Write(SCOPE, "effect", intent.ref, intent)))
        return transaction(writes)

    repo.transaction = race
    with pytest.raises(HTTPException) as rejected:
        executor.reconcile(SCOPE, running.ref, expected_revision=running.revision)
    assert rejected.value.detail["code"] == "revision_conflict"
    assert repo.get(SCOPE, "operation", running.ref, OnboardingOperation) == running
    assert repo.get(SCOPE, "plan-status", "plan-status:" + plan.ref, PlanStatus).state == "applying"
    assert repo.get(SCOPE, "effect", running.effect_refs[0], EffectRecord).state == "dispatching"
    assert adapter.starts == 0


def test_runtime_routing_uses_its_own_purpose_verified_input_and_exact_runtime_fence():
    from dataclasses import replace
    from types import SimpleNamespace

    from aigp_console_api.onboarding_contracts import ArtifactInventory, RuntimeRoutingSubjectRef

    service, repo, user, binding, old_operation, adapter, authority, _ = prepared_operation()
    bootstrap = service.plan_projection(binding, old_operation.plan_ref)["plan"]
    artifact = bootstrap.subject.input_artifact
    runtime_ref = "runtime-binding:controlled"
    subject = RuntimeRoutingSubjectRef(kind="runtime-routing-input", input_artifact=artifact,
                                       runtime_binding_ref=runtime_ref)
    command = envelope(PlanCreatePayload, {"purpose": "runtime_routing", "subject": subject})
    service.adapters["controlled-write"] = replace(service.adapters["controlled-write"],
                                                   purposes=frozenset({"bootstrap", "runtime_routing"}))
    service.planners["runtime_routing"] = lambda *_: PlanPreview(
        read_set=bootstrap.read_set, effects=bootstrap.effects, compensation_policy=bootstrap.compensation_policy)
    with pytest.raises(HTTPException) as missing:
        service.create_plan(binding, user, "runtime-missing-artifact", command)
    assert missing.value.status_code == 404
    repo.insert(SCOPE, "artifact", artifact.artifact_ref, ArtifactInventory(
        **header(artifact.artifact_ref, SCOPE, "publisher:controlled"), artifact=artifact))
    with pytest.raises(HTTPException) as unfenced:
        service.create_plan(binding, user, "runtime-missing-fence", command)
    assert unfenced.value.status_code == 409
    service.read_set_resolver = lambda bound, read: SimpleNamespace(revision=1) if (
        bound.scope_ref == SCOPE and read.subject_ref == runtime_ref
        and read.subject_kind == "runtime-binding") else None
    service.planners["runtime_routing"] = lambda *_: PlanPreview(
        read_set=(*bootstrap.read_set, ReadSetSubject(
            subject_ref=runtime_ref, subject_kind="runtime-binding", logical_revision=1,
            observed_at=datetime.now(UTC), invalidation_rule_ref="rule:exact-runtime-binding")),
        effects=bootstrap.effects, compensation_policy=bootstrap.compensation_policy)
    projection = service.create_plan(binding, user, "runtime-reviewed-plan", command)
    assert projection["plan"].purpose == "runtime_routing"
    approved = service.approve(binding, projection["plan"].ref, second_approver(user), "runtime-approve", envelope(
        ApprovalPayload, {"plan_digest": projection["plan"].plan_digest,
                          "decision": "approve", "reason_code": "controlled_runtime_review"},
        revision=projection["status"].revision, subject=projection["status"].ref))
    operation = service.apply(binding, projection["plan"].ref, user, "runtime-apply", envelope(
        ApplyPayload, {"plan_digest": projection["plan"].plan_digest,
                       "approval_ref": approved["status"].approval_ref},
        revision=approved["status"].revision, subject=approved["status"].ref))
    result = OnboardingExecutor(service).run(SCOPE, operation.ref)
    assert result.state == "succeeded" and adapter.starts == 1
    assert service.summary(binding)["admission"].state == "quarantined"


def test_identity_admin_loads_an_empty_scope_list_without_application_read(monkeypatch):
    from dataclasses import replace

    from aigp_console_api.auth import resolve_principal
    from aigp_console_api.main import create_app
    from aigp_console_api.onboarding import service as service_module
    from aigp_console_api.state import ConsoleState

    service, repo, user, binding = fixture_service()
    monkeypatch.setattr(service_module, "service_from_environment", lambda state: service)
    app = create_app(ConsoleState())
    identity_admin = replace(user, actions=frozenset({"identity:read", "identity:manage", "settings:read"}),
                             scope_refs=frozenset({SCOPE}), action_scope_refs={})
    app.dependency_overrides[resolve_principal] = lambda: identity_admin
    client = TestClient(app)
    assert client.get("/v1/scopes").status_code == 200
    assert client.get("/v1/scopes").json() == []
    app.dependency_overrides[resolve_principal] = lambda: replace(identity_admin, actions=frozenset({"retention:manage"}))
    assert client.get("/v1/scopes").status_code == 403
