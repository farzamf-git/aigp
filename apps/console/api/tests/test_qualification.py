"""CTL-4: release qualification and the registry lifecycle (T6, CB5, L1), fakes only, no network."""
from __future__ import annotations

from datetime import UTC, datetime
from types import SimpleNamespace

import pytest
from fastapi import HTTPException

from agentic_harness.core import ControlProfileManifest
from agentic_harness.core.clock import FixedClock
from agentic_harness.core.control_bundle import ControlBundle, KeysStorageRules
from agentic_harness.core.control_catalog import CatalogLevel, CiCdBaseline, CiGate, ControlCatalog
from aigp_console_api.catalog_validation import CatalogRefused
from aigp_console_api.contracts import ReleaseCandidate
from aigp_console_api.control_bundles import ControlBundlePublisher
from aigp_console_api.qualification import (
    AgentRegistryReleases,
    QualificationService,
    RecordsDecision,
    RegistryApprovalRefused,
    ReleaseSubmission,
    StageRecordsApproval,
    deployable,
    registry_from_environment,
    release_key,
)
from aigp_console_api.services import ControlService
from aigp_console_api.state import ConsoleState

DIGEST = "sha256:" + "a" * 64
SCOPE = "organisation:hub"
REF = release_key("candidate:probe")


class FakeRegistry:
    """Fake Agent Registry release calls; can raise on decide."""
    def __init__(self, error=None):
        self.calls, self.error = [], error

    def approve(self, record, stage, records, *, approver):
        """Record an approve call."""
        self.calls.append(("approve", record.release_ref, stage, approver, *sorted(records)))

    def deprecate(self, records, *, reason):
        """Record a deprecate call."""
        self.calls.append(("deprecate", *sorted(records)))

    def decide(self, stage, kit_digest, records, *, status, reason):
        """Record a decide call, or raise the configured error."""
        if isinstance(self.error, Exception):
            raise self.error
        self.calls.append((status, stage, kit_digest, reason, *sorted(records)))


def refs(prefix="rec0", version="1"):
    """The hook-up input registry_record_ids (hookup_kit.RegistryRecordRef by artifact ref)."""
    return {name: {"record_id": f"{prefix}{index:08d}", "name": name, "record_version": version}
            for index, name in enumerate(("probe.RuntimeTarget", "probe.SearchDocsTarget"))}


def head(version=1, digest=DIGEST):
    """A bundle head stub with the given version and digest."""
    return SimpleNamespace(version=version, bundle_digest=digest)


@pytest.fixture
def state():
    state = ConsoleState()
    state.candidates["candidate:probe"] = ReleaseCandidate(
        candidate_ref="candidate:probe", release_id="release:1", system_ref="system:reference", system_digest=DIGEST,
        control_profile_ref="control:hub", control_profile_digest=DIGEST, source_revision="commit:1",
        signature_ref="issuer:fixture", ci_profile_ref="ci:reference@1", state="certified", evidence_refs=(),
        created_at=datetime(2026, 11, 4, tzinfo=UTC))
    state.systems["system:reference"] = SimpleNamespace(application_ref="application:reference")
    state.control_bundle_heads[SCOPE] = head()
    return state


def submitted(state, registry=None):
    """Submit the probe candidate to dev and return the service."""
    service = QualificationService(state, registry=registry if registry is not None else FakeRegistry())
    service.submit(ReleaseSubmission(candidate_ref="candidate:probe", kit_digest=DIGEST,
                                     conformance_report_digest=DIGEST, control_scope_ref=SCOPE, stage="dev",
                                     registry_record_ids=refs()), "actor:builder")
    return service


def test_hermetic_journey_submit_evidence_candidate_registered(state):
    registry = FakeRegistry()
    service = submitted(state, registry)
    assert (state.release_records[REF].stage, state.release_records[REF].evidence) == ("candidate", "pending")
    service.approve_evidence(REF, 0, "actor:controller")
    record = service.approve(REF, 1, "actor:controller")
    assert (record.stage, list(record.registry_records), record.version) == ("approved", ["dev"], 2)
    assert registry.calls == [("approve", REF, "dev", "actor:controller", *refs())]
    # One outbox event per registry change, written in the same commit.
    assert [(event.stage, event.evidence, event.record_version) for event in sorted(
        state.release_outbox.values(), key=lambda item: item.record_version)] == [
        ("candidate", "pending", 0), ("candidate", "approved", 1), ("approved", "approved", 2)]


def test_candidate_approval_is_refused_before_evidence_approval(state):
    registry = FakeRegistry()
    service = submitted(state, registry)
    with pytest.raises(HTTPException) as refused:
        service.approve(REF, 0, "actor:controller")
    assert refused.value.status_code == 409 and "evidence" in refused.value.detail
    assert state.release_records[REF].stage == "candidate" and not registry.calls


def test_the_approver_is_not_the_submitter(state):
    service = submitted(state)
    for decide in (lambda: service.approve_evidence(REF, 0, "actor:builder"),
                   lambda: service.reject(REF, 0, "actor:builder", "mine")):
        with pytest.raises(HTTPException) as refused:
            decide()
        assert refused.value.status_code == 403
    service.approve_evidence(REF, 0, "actor:controller")
    with pytest.raises(HTTPException) as refused:
        service.approve(REF, 1, "actor:builder")
    assert refused.value.status_code == 403


@pytest.mark.parametrize("moved", [head(version=2), head(digest="sha256:" + "b" * 64), None])
def test_approval_is_409_when_the_bundle_head_moved(state, moved):
    service = submitted(state)
    service.approve_evidence(REF, 0, "actor:controller")
    if moved is None:
        del state.control_bundle_heads[SCOPE]
    else:
        state.control_bundle_heads[SCOPE] = moved
    with pytest.raises(HTTPException) as refused:
        service.approve(REF, 1, "actor:controller")
    assert refused.value.status_code == 409 and "head moved" in refused.value.detail


def test_stale_version_writes_neither_record_nor_outbox(state):
    service = submitted(state)
    before = (dict(state.release_records), dict(state.release_outbox))
    with pytest.raises(HTTPException) as refused:
        service.approve_evidence(REF, 5, "actor:controller")
    assert refused.value.status_code == 409
    assert (dict(state.release_records), dict(state.release_outbox)) == before


def test_an_out_of_order_event_does_not_deploy_a_retired_release(state):
    registry = FakeRegistry()
    service = submitted(state, registry)
    service.approve_evidence(REF, 0, "actor:controller")
    service.approve(REF, 1, "actor:controller")
    approved_event = next(item for item in state.release_outbox.values() if item.stage == "approved")
    assert deployable(state, approved_event) is state.release_records[REF]
    service.move(REF, 2, "actor:controller", "retired", "Revoked")
    assert registry.calls[-1] == ("deprecate", "dev")
    assert deployable(state, approved_event) is None  # the consumer re-reads the record


def test_lifecycle_moves_only_forward(state):
    service = submitted(state)
    with pytest.raises(HTTPException) as refused:
        service.move(REF, 0, "actor:execute", "deployed", "too early")
    assert refused.value.status_code == 409
    service.approve_evidence(REF, 0, "actor:controller")
    service.reject(REF, 1, "actor:controller", "The candidate is withdrawn")
    assert state.release_records[REF].stage == "retired"  # accepted evidence: reject retires the candidate
    with pytest.raises(HTTPException):
        service.approve(REF, 2, "actor:controller")


def test_without_native_registry_approval_fails_closed(state):
    service = submitted(state)
    service._registry = None
    service.approve_evidence(REF, 0, "actor:controller")
    with pytest.raises(HTTPException) as refused:
        service.approve(REF, 1, "actor:controller")
    assert refused.value.status_code == 503 and state.release_records[REF].stage == "candidate"


def colours(state):
    """Each evidence item's colour on the release record."""
    return {item.item_ref: item.colour for item in state.release_records[REF].evidence_items}


def test_an_unsigned_local_candidate_is_submitted_with_a_red_signature_item(state):
    state.candidates["candidate:probe"] = state.candidates["candidate:probe"].model_copy(
        update={"signature_ref": "signature:local-development:unsigned", "state": "submitted"})
    submitted(state)
    assert colours(state)["ci:signature"] == "red"
    assert state.release_records[REF].evidence == "pending"


def test_a_failed_candidate_is_not_submitted(state):
    state.candidates["candidate:probe"] = state.candidates["candidate:probe"].model_copy(update={"state": "failed"})
    with pytest.raises(HTTPException) as refused:
        submitted(state)
    assert refused.value.status_code == 422 and not state.release_records


def evidence_hub(*items):
    """A hub catalog with the given evidence requirements."""
    from agentic_harness.core.control_catalog import EvidenceRequirement

    requirements = [EvidenceRequirement(item_ref=ref, kind=kind, green="g", yellow="y", red="r", max_age_hours=age)
                    for ref, kind, age in items]
    return SimpleNamespace(ci_cd=SimpleNamespace(required_evidence=requirements))


def submit_with(state, evidence, catalog=None, actor="actor:builder"):
    """Submit the probe candidate with the given evidence and catalog."""
    service = QualificationService(state, registry=FakeRegistry(), catalog=lambda scope: catalog, clock=FixedClock(NOW))
    service.submit(ReleaseSubmission(candidate_ref="candidate:probe", kit_digest=DIGEST,
                                     conformance_report_digest=DIGEST, control_scope_ref=SCOPE, stage="dev",
                                     registry_record_ids=refs(), evidence=evidence), actor)
    return service


NOW = datetime(2026, 11, 19, 12, tzinfo=UTC)  # the clock submit_with gives the service
HUB = evidence_hub(("eval:quality", "evaluation", None), ("eval:safety", "evaluation", None),
                   ("guardrail:np", "guardrail", 24))


def test_a_missing_evaluation_shows_red_and_the_release_is_not_refused(state):
    submit_with(state, {"eval:quality": {"outcome": "passed", "observed_at": NOW.isoformat()},
                        "guardrail:np": {"outcome": "passed", "observed_at": NOW.isoformat()}}, HUB)
    seen = colours(state)
    assert seen["eval:safety"] == "red" and seen["eval:quality"] == "green" and seen["guardrail:np"] == "green"
    missing = next(item for item in state.release_records[REF].evidence_items if item.item_ref == "eval:safety")
    assert "EVIDENCE_MISSING" in missing.cause
    assert state.release_records[REF].evidence == "pending"


def test_partial_or_stale_evidence_is_yellow_and_unreadable_evidence_is_red(state):
    submit_with(state, {"eval:quality": {"outcome": "partial", "observed_at": NOW.isoformat()},
                        "eval:safety": {"outcome": "passed"},
                        "guardrail:np": {"outcome": "passed", "observed_at": "2026-01-01T00:00:00+00:00"}}, HUB)
    seen = colours(state)
    assert seen["eval:quality"] == "yellow" and seen["guardrail:np"] == "yellow"
    unreadable = next(item for item in state.release_records[REF].evidence_items if item.item_ref == "eval:safety")
    assert unreadable.colour == "red" and "cannot be read" in unreadable.cause


def test_failed_evidence_is_red(state):
    submit_with(state, {"eval:quality": {"outcome": "failed", "observed_at": NOW.isoformat(), "detail": "score 0.2 < 0.8"}}, HUB)
    failed = next(item for item in state.release_records[REF].evidence_items if item.item_ref == "eval:quality")
    assert failed.colour == "red" and "0.2" in failed.cause


def test_build_cannot_submit_the_signature_or_an_item_control_does_not_require(state):
    for evidence in ({"ci:signature": {"outcome": "passed", "observed_at": NOW.isoformat()}},
                     {"eval:invented": {"outcome": "passed", "observed_at": NOW.isoformat()}}):
        with pytest.raises(HTTPException) as refused:
            submit_with(state, evidence, HUB)
        assert refused.value.status_code == 422 and not state.release_records


def test_send_back_keeps_the_release_open_with_the_reason_and_build_submits_again(state):
    service = submit_with(state, {}, HUB)
    service.reject(REF, 0, "actor:controller", "Run the safety evaluation")
    record = state.release_records[REF]
    assert record.stage == "candidate" and record.evidence == "rejected" and "safety" in record.reason
    with pytest.raises(HTTPException):  # nothing to accept until Build submits again
        service.approve_evidence(REF, 1, "actor:controller")
    submit_with(state, {"eval:safety": {"outcome": "passed", "observed_at": NOW.isoformat()}}, HUB)
    record = state.release_records[REF]
    assert record.evidence == "pending" and record.version == 2 and colours(state)["eval:safety"] == "green"


def test_build_cannot_resubmit_evidence_the_controller_has_not_sent_back(state):
    submit_with(state, {}, HUB)
    with pytest.raises(HTTPException) as refused:
        submit_with(state, {"eval:safety": {"outcome": "passed", "observed_at": NOW.isoformat()}}, HUB)
    assert refused.value.status_code == 409


def test_accept_records_the_colours_the_controller_saw_and_the_release_reaches_the_register(state):
    registry = FakeRegistry()
    service = submit_with(state, {"eval:quality": {"outcome": "passed", "observed_at": NOW.isoformat()}}, HUB)
    service._registry = registry
    service.approve_evidence(REF, 0, "actor:controller")
    accepted = state.release_records[REF].accepted_colours
    assert accepted["eval:quality"] == "green" and accepted["eval:safety"] == "red"
    record = service.approve(REF, 1, "actor:controller")
    assert record.stage == "approved" and registry.calls[-1][0] == "approve"


def test_required_evidence_adds_the_profiles_evaluations_and_the_signature():
    from aigp_console_api.qualification import required_evidence

    items = required_evidence(evidence_hub(("eval:quality", "evaluation", None)),
                              SimpleNamespace(evaluation_profile_refs=("eval:quality", "eval:control")),
                              SimpleNamespace(evaluation_profile_refs=("eval:builder",)))
    refs_ = [item.item_ref for item in items]
    assert refs_.count("eval:quality") == 1 and {"eval:control", "eval:builder", "ci:signature"} <= set(refs_)


def test_a_promoted_stage_is_approved_in_its_own_registry_by_someone_other_than_the_submitter(state):
    registry = FakeRegistry()
    service = submitted(state, registry)
    copies = StageRecordsApproval(expected_version=0, registry_record_ids=refs("tst0"))
    with pytest.raises(HTTPException) as refused:  # a candidate: approve the release first
        service.approve_stage(REF, "test", copies, "actor:controller")
    assert refused.value.status_code == 409
    service.approve_evidence(REF, 0, "actor:controller")
    service.approve(REF, 1, "actor:controller")
    copies = copies.model_copy(update={"expected_version": 2})
    with pytest.raises(HTTPException) as refused:  # two-person: the Build submitter never approves
        service.approve_stage(REF, "test", copies, "actor:builder")
    assert refused.value.status_code == 403
    other = StageRecordsApproval.model_validate({"expected_version": 2, "registry_record_ids": refs("tst0", "2")})
    with pytest.raises(HTTPException) as refused:  # another version is not the approved release
        service.approve_stage(REF, "test", other, "actor:controller")
    assert refused.value.status_code == 409
    record = service.approve_stage(REF, "test", copies, "actor:controller")
    assert list(record.registry_records) == ["dev", "test"] and record.version == 3
    assert registry.calls[-1] == ("approve", REF, "test", "actor:controller", *refs())
    service.move(REF, 3, "actor:controller", "deprecated", "Retired")
    assert registry.calls[-1] == ("deprecate", "dev", "test")


DEV_ARN = "arn:aws:agent-registry:us-west-2:123456789012:registry/devregistry01"
TEST_ARN = "arn:aws:agent-registry:us-west-2:123456789012:registry/testregistry"


def test_native_approval_approves_only_build_submitted_records_of_the_release_in_the_stage_registry():
    from agentic_harness.control_plane.registry.providers.aws.control import stage_registries
    from agentic_harness_delivery.deployment.hookup_kit import RegistryRecordRef

    ids = refs()
    records = {ref["record_id"]: {"status": "PENDING_APPROVAL", "name": name, "recordVersion": "1",
                                  "customMetadata": {"artifact_digest": DIGEST}} for name, ref in ids.items()}
    first, second = sorted(records)
    records[second]["status"] = "APPROVED"
    calls, tags = [], {DEV_ARN: {"aigp:stage": "dev"}, TEST_ARN: {"aigp:stage": "test"}}
    port = SimpleNamespace(
        stage_registries=lambda arns: stage_registries(arns, tags.__getitem__),
        get_record=lambda registry_id, record_id: (calls.append(("get", registry_id)), records[record_id])[1],
        update_status=lambda registry_id, record_id, *, status, reason: calls.append((status, registry_id, record_id)))
    native = AgentRegistryReleases(port, stage_registries=f"{DEV_ARN},{TEST_ARN}")
    record = SimpleNamespace(release_ref=REF, kit_digest=DIGEST, evidence_approved_by_ref="actor:a")
    refs_ = {name: RegistryRecordRef.model_validate(ref) for name, ref in ids.items()}
    native.approve(record, "dev", refs_, approver="actor:b")  # the approved one converges, the pending one is approved
    native.deprecate({"dev": {"probe.RuntimeTarget": refs_["probe.RuntimeTarget"]}}, reason="Retired")
    assert [call for call in calls if call[0] != "get"] == [("APPROVED", "devregistry01", first),
                                                            ("DEPRECATED", "devregistry01", first)]
    assert {call[1] for call in calls} == {"devregistry01"}  # the dev records are read in the dev registry only
    with pytest.raises(RegistryApprovalRefused, match="aigp:stage=prod"):  # no registry for the stage: refused
        native.approve(record, "prod", refs_, approver="actor:b")
    records[first]["customMetadata"] = {"artifact_digest": "sha256:" + "f" * 64}
    with pytest.raises(RegistryApprovalRefused):  # another kit's record is never approved for this release
        native.approve(record, "dev", refs_, approver="actor:b")
    records[first].update(customMetadata={"artifact_digest": DIGEST}, recordVersion="2")
    with pytest.raises(RegistryApprovalRefused):  # not the version Build submitted
        native.approve(record, "dev", refs_, approver="actor:b")
    records[first].update(recordVersion="1", status="DRAFT")
    with pytest.raises(RegistryApprovalRefused):  # Build did not submit it
        native.approve(record, "dev", refs_, approver="actor:b")
    with pytest.raises(ValueError, match="one per stage"):  # an untagged or repeated stage registry fails closed
        stage_registries(f"{DEV_ARN},{DEV_ARN}", tags.__getitem__)


def decision(stage="dev"):
    """A records decision for the given stage."""
    return RecordsDecision(control_scope_ref=SCOPE, stage=stage, kit_digest=DIGEST, registry_record_ids=refs(),
                           reason="np registry flow")


def test_control_decides_build_submitted_records_without_a_release(state):
    registry = FakeRegistry()
    service = QualificationService(state, registry=registry)
    view = service.decide_records(decision(), "actor:b", approve=True)
    assert (view.status, view.decided_by_ref) == ("APPROVED", "actor:b")
    service.decide_records(decision(), "actor:b", approve=False)
    assert [call[:3] for call in registry.calls] == [("APPROVED", "dev", DIGEST), ("REJECTED", "dev", DIGEST)]
    assert "actor:b" in registry.calls[0][3] and "np registry flow" in registry.calls[0][3]  # audit in statusReason
    state.hookups["hookup:1"] = SimpleNamespace(attributes={"kit_digest": DIGEST, "prepared_by": "actor:b"})
    with pytest.raises(HTTPException) as refused:  # the kit's hook-up preparer cannot approve its records
        service.decide_records(decision(), "actor:b", approve=True)
    assert refused.value.status_code == 403 and len(registry.calls) == 2


@pytest.mark.parametrize(("error", "code"), [(RegistryApprovalRefused("not pending"), 409),
                                             (RuntimeError("AccessDenied"), 502)])
def test_a_refused_or_failing_registry_never_reads_as_decided(state, error, code):
    with pytest.raises(HTTPException) as refused:
        QualificationService(state, registry=FakeRegistry(error)).decide_records(decision(), "actor:b", approve=True)
    assert refused.value.status_code == code and str(error) in refused.value.detail  # AWS error text unmasked


def test_native_decision_checks_every_record_before_changing_any():
    from agentic_harness.control_plane.registry.providers.aws.control import stage_registries
    from agentic_harness_delivery.deployment.hookup_kit import RegistryRecordRef

    ids = refs()
    records = {ref["record_id"]: {"status": "PENDING_APPROVAL", "name": name, "recordVersion": "1",
                                  "customMetadata": {"artifact_digest": DIGEST}} for name, ref in ids.items()}
    updates = []
    port = SimpleNamespace(
        stage_registries=lambda arns: stage_registries(arns, {DEV_ARN: {"aigp:stage": "dev"}}.__getitem__),
        get_record=lambda registry_id, record_id: records[record_id],
        update_status=lambda registry_id, record_id, *, status, reason: updates.append((status, record_id)))
    native = AgentRegistryReleases(port, stage_registries=DEV_ARN)
    refs_ = {name: RegistryRecordRef.model_validate(ref) for name, ref in ids.items()}
    first, second = sorted(records)
    records[second]["status"] = "APPROVED"
    with pytest.raises(RegistryApprovalRefused):  # an approved record is not pending: nothing is rejected
        native.decide("dev", DIGEST, refs_, status="REJECTED", reason="r")
    with pytest.raises(RegistryApprovalRefused, match="aigp:stage=test"):  # wrong stage: refused
        native.decide("test", DIGEST, refs_, status="APPROVED", reason="r")
    assert updates == []
    native.decide("dev", DIGEST, refs_, status="APPROVED", reason="r")
    assert updates == [("APPROVED", first)]


def test_registry_from_environment_is_explicit():
    assert registry_from_environment({}) is None
    with pytest.raises(RuntimeError):
        registry_from_environment({"AIGP_AGENT_REGISTRY_ARNS": DEV_ARN})


# The catalog submit route: activation passes the ControlCatalog only after assert_enforceable.

class Store:
    """Fake create-only object store."""
    def __init__(self):
        self.objects = {}

    def put_create_only(self, key, content):
        """Store the object and return a version ID."""
        self.objects[key] = content
        return f"v-{len(self.objects)}"


def catalog():
    """A hub control catalog with a minimal CI/CD baseline."""
    return ControlCatalog(
        bundle_ref="placeholder@1", bundle_digest="sha256:" + "0" * 64, level=CatalogLevel.HUB,
        allowed_regions=("us-west-2",), ci_cd=CiCdBaseline(
            ci_required_gates=(CiGate.TESTS,), cd_stages=("dev", "prod"), flow_steps=("preflight", "apply"),
            promotion_approval_required=True, rollback_rule_ref="rollback:v1", retirement_rule_ref="retire:v1"))


@pytest.fixture
def control():
    from cryptography.hazmat.primitives import hashes
    from cryptography.hazmat.primitives.asymmetric import ec

    key = ec.generate_private_key(ec.SECP256R1())
    signer = SimpleNamespace(algorithm="ECDSA_SHA_256", key_id="arn:aws:kms:us-west-2:111122223333:key/k",
                             sign=lambda payload: key.sign(payload, ec.ECDSA(hashes.SHA256())))
    state, store = ConsoleState(), Store()
    publisher = ControlBundlePublisher(store=store, signer=signer, environment="environment:np",
                                       lookups=SimpleNamespace(describe=lambda arn: None))
    service = ControlService(state, bundle_publisher=publisher)
    draft = service.create_draft(ControlProfileManifest(
        profile_id="control:hub", version=1, scope_ref=SCOPE, identity_profile_ref="identity:strict@1",
        policy_profile_refs=("policy:baseline@1",), contract_profile_refs=("contracts:strict@1",),
        observability_profile_ref="observability:e2e@1", health_profile_ref="health:production@1",
        ci_profile_ref="ci:release@1", cd_profile_ref="cd:production@1", mode="enforce"))
    return state, store, service, draft


def test_a_catalog_that_cannot_be_enforced_publishes_nothing(control):
    state, store, service, draft = control
    with pytest.raises(CatalogRefused) as refused:  # the default rules leave the hub KMS baseline unset
        service.activate(draft.draft_ref, expected_digest=draft.effective_digest, activated_by_ref="actor:admin",
                         authorization_decision_ref="auth:test", catalog=catalog())
    assert [item.path for item in refused.value.findings] == ["bundle.keys_storage"]
    assert not store.objects and SCOPE not in state.control_bundle_heads and SCOPE not in state.activations


def test_an_enforceable_catalog_is_published_with_the_activation(control):
    state, store, service, draft = control
    rules = ControlBundle(bundle_id="ignored", version=1, scope_ref="ignored",
                          keys_storage=KeysStorageRules(customer_managed_keys_required=False))
    service.activate(draft.draft_ref, expected_digest=draft.effective_digest, activated_by_ref="actor:admin",
                     authorization_decision_ref="auth:test", catalog=catalog(), rules=rules)
    published = state.control_bundle_heads[SCOPE]
    assert published.catalog is not None and published.version == 1 and SCOPE in state.activations


def test_a_console_without_a_publisher_refuses_a_catalog():
    state = ConsoleState()
    with pytest.raises(HTTPException) as refused:
        ControlService(state)._bundle_records(None, None, catalog())
    assert refused.value.status_code == 409


@pytest.mark.parametrize("setting", [False, True, None])  # off, on, missing (owner 2026-12-12)
def test_the_switch_lets_the_submitter_approve_its_own_release_only_when_off(state, separation_of_duties, setting):
    separation_of_duties(setting)
    registry = FakeRegistry()
    service = submitted(state, registry)
    if setting is not False:
        with pytest.raises(HTTPException) as refused:
            service.approve_evidence(REF, 0, "actor:builder")
        assert refused.value.status_code == 403
        return
    service.approve_evidence(REF, 0, "actor:builder")
    record = service.approve(REF, 1, "actor:builder")
    assert (record.stage, record.approved_by_ref, record.separation_of_duties) == ("approved", "actor:builder", "off (demo)")
    copies = StageRecordsApproval(expected_version=2, registry_record_ids=refs("tst0"))
    assert service.approve_stage(REF, "test", copies, "actor:builder").separation_of_duties == "off (demo)"


@pytest.mark.parametrize("setting", [False, True, None])  # off, on, missing (owner 2026-12-12)
def test_the_switch_lets_the_hookup_preparer_decide_its_registry_records_only_when_off(state, separation_of_duties,
                                                                                    setting):
    separation_of_duties(setting)
    registry = FakeRegistry()
    service = QualificationService(state, registry=registry)
    state.hookups["hookup:1"] = SimpleNamespace(attributes={"kit_digest": DIGEST, "prepared_by": "actor:b"})
    if setting is not False:
        with pytest.raises(HTTPException) as refused:
            service.decide_records(decision(), "actor:b", approve=True)
        assert refused.value.status_code == 403 and not registry.calls
        return
    service.decide_records(decision(), "actor:b", approve=True)
    assert "separation of duties off (demo)" in registry.calls[0][3]  # the audit is the record's statusReason
