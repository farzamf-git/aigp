"""Local and isolated rungs for the Build Review and IAM Review agents (plan WP BLD-4)."""
import dataclasses
import hashlib
import json
from datetime import UTC, datetime

import pytest
from fastapi import FastAPI, HTTPException
from fastapi.testclient import TestClient

from agentic_harness.core.control_catalog import (
    CiCdBaseline,
    CiGate,
    ControlCatalog,
    McpServerEntry,
)
from agentic_harness.shared.contracts.inference import InferenceResponse
from agentic_harness.shared.identity import PrincipalIdentity, PrincipalType
from aigp_console_api import build_review as checks
from aigp_console_api import aigp_agents
from aigp_console_api.adoption import apply_adoption_bundle
from aigp_console_api.auth import ConsolePrincipal, resolve_principal
from aigp_console_api.build_review_routes import build_review_router
from aigp_console_api.contracts import CIGateOutcome, ReleaseCandidate
from aigp_console_api.control_bundles import ControlBundleHead, ObjectPin
from aigp_console_api.providers.aws.reference import adoption_factory
from aigp_console_api.services import _digest
from aigp_console_api.state import ConsoleState

DIGEST = "sha256:" + "a" * 64
ARN = "arn:aws:bedrock:us-west-2:111122223333:application-inference-profile/p1"
RECORD = "arn:aws:bedrock-agentcore:us-west-2:111122223333:registry/r1"
GATES = (CiGate.TESTS, CiGate.SECURITY, CiGate.EVALUATIONS)
ANSWER = {"summary": "One rule is unknown.", "recommendations": ["Attach the IAM analysis report."],
          "proposed_configuration": {}}


def hub_catalog(use_cases=("system:reference",), **changes):
    """A hub control catalog for the given use cases, with field overrides."""
    return ControlCatalog(
        bundle_ref="hub@1", bundle_digest=DIGEST, level="hub", allowed_regions=("us-west-2",),
        models=({"model_id": "us.anthropic.claude-haiku-5-5", "region": "us-west-2", "inference_profile_arn": ARN,
                 "source_profile_arn": ARN.replace("p1", "p0"), "destination_model_arns": (ARN,),
                 "use_case_ref": "probe", "lob_ref": "lob-a"},),
        tools=({"tool_id": "search_docs", "kind": "retrieval", "target_arn": ARN.replace("p1", "t1"),
                "data_classification": "internal"},),
        mcp_servers=(McpServerEntry(server_id="shared", level="hub", registry_record_arn=RECORD,
                                    endpoint="https://shared.example.com/mcp", allowed_use_case_refs=use_cases,
                                    tool_policies=({"tool_name": "lookup", "engine": "cedar", "policy_ref": "p@1"},)),),
        ci_cd=CiCdBaseline(ci_required_gates=GATES, cd_stages=("dev", "prod"), flow_steps=("preflight", "apply"),
                           promotion_approval_required=True, rollback_rule_ref="r@1", retirement_rule_ref="t@1"),
        **changes)


def outcomes(**states):
    """CI gate outcomes from check name to state."""
    return tuple(CIGateOutcome(check_ref=name, kind="evaluation" if name == "evaluations" else "ci", state=value)
                 for name, value in states.items())


def candidate(state_map=None, ref="candidate:probe"):
    """A release candidate with the given gate states."""
    gates = state_map if state_map is not None else {"tests": "passed", "security": "passed", "evaluations": "passed"}
    return ReleaseCandidate(candidate_ref=ref, release_id="release:1", system_ref="system:reference",
                            system_digest=DIGEST, control_profile_ref="control:hub", control_profile_digest=DIGEST,
                            source_revision="commit:1", signature_ref="issuer:fixture", ci_profile_ref="ci:reference@1",
                            state="certified", evidence_refs=(), created_at=datetime.now(UTC),
                            gate_outcomes=outcomes(**gates))


def iam_report(*findings, checks_run=tuple(checks.IamCheck), subject_kind="kit"):
    """An IAM analysis report holding the given findings."""
    return checks.IamAnalysisReport(subject_kind=subject_kind, subject_digest=DIGEST, checks_run=checks_run,
                                    denied_actions=("iam:CreateUser", "organizations:LeaveOrganization"),
                                    findings=findings)


def finding(check, **changes):
    """One IAM finding for the given check."""
    return checks.IamFinding(check=check, resource_ref="role:probe-runtime", issue_code=f"{check}-issue", **changes)


def statuses(review):
    """Each rule's status and blocking flag from a build review."""
    return {item.rule_id: (item.status.value, item.blocking) for item in review.results}


def test_every_rule_met_passes_and_the_digest_is_stable():
    review = checks.review_candidate(candidate(), hub=hub_catalog(), iam_report=iam_report(), iam_analysis="block",
                                     uses=checks.CatalogUses(model_ids=("us.anthropic.claude-haiku-5-5",),
                                                             tool_ids=("search_docs",), mcp_server_ids=("shared",)))
    assert review.passed and set(statuses(review).values()) == {("met", True)}
    assert review.digest == checks.review_candidate(candidate(), hub=hub_catalog(), iam_report=iam_report(),
        iam_analysis="block", uses=checks.CatalogUses(model_ids=("us.anthropic.claude-haiku-5-5",),
        tool_ids=("search_docs",), mcp_server_ids=("shared",))).digest


@pytest.mark.parametrize("case", ["no_catalog", "no_iam_report", "unknown_gate", "missing_gate", "check_not_run"])
def test_unknown_never_passes(case):
    hub = None if case == "no_catalog" else hub_catalog()
    report = None if case == "no_iam_report" else iam_report(
        checks_run=(checks.IamCheck.VALIDATE_POLICY, checks.IamCheck.PERMISSIONS_BOUNDARY)
        if case == "check_not_run" else tuple(checks.IamCheck))
    gates = {"tests": "unknown", "security": "passed", "evaluations": "passed"} if case == "unknown_gate" else (
        {"tests": "passed", "evaluations": "passed"} if case == "missing_gate" else None)
    review = checks.review_candidate(candidate(gates), hub=hub, iam_report=report, iam_analysis="report")
    assert not review.passed
    assert any(status == "unknown" for status, _ in statuses(review).values())


def test_a_failed_gate_and_a_catalog_outsider_are_missing():
    review = checks.review_candidate(candidate({"tests": "failed", "security": "passed", "evaluations": "passed"}),
                                     hub=hub_catalog(), iam_report=iam_report(), iam_analysis="report",
                                     uses=checks.CatalogUses(model_ids=("gpt-unknown",)))
    result = statuses(review)
    assert result["hub:gate:tests"] == ("missing", True) and result["hub:catalog:model:gpt-unknown"] == ("missing", True)
    assert not review.passed
    other = checks.review_candidate(candidate(), hub=hub_catalog(use_cases=("system:other",)), iam_report=iam_report(),
                                    uses=checks.CatalogUses(mcp_server_ids=("shared",)), iam_analysis="report")
    assert statuses(other)["hub:catalog:mcp:shared"] == ("missing", True)


@pytest.mark.parametrize("iam_analysis", ["report", "block"])
@pytest.mark.parametrize("check", checks.REQUIRED_IAM_CHECKS)
def test_validation_errors_boundary_and_denied_actions_block_in_both_profiles(iam_analysis, check):
    review = checks.review_candidate(candidate(), hub=hub_catalog(), iam_report=iam_report(finding(check)),
                                     iam_analysis=iam_analysis)
    assert statuses(review)[f"iam:{check.value}"] == ("missing", True) and not review.passed


@pytest.mark.parametrize("check", sorted(checks.ADVISORY_IAM_CHECKS))
def test_advisory_findings_report_in_demo_and_block_in_prod(check):
    report = iam_report(finding(check))
    demo = checks.review_candidate(candidate(), hub=hub_catalog(), iam_report=report, iam_analysis="report")
    prod = checks.review_candidate(candidate(), hub=hub_catalog(), iam_report=report, iam_analysis="block")
    assert statuses(demo)[f"iam:{check.value}"] == ("missing", False) and demo.passed
    assert statuses(prod)[f"iam:{check.value}"] == ("missing", True) and not prod.passed


def test_validate_policy_warnings_are_not_errors():
    report = iam_report(finding(checks.IamCheck.VALIDATE_POLICY, finding_type="SECURITY_WARNING"))
    assert checks.review_candidate(candidate(), hub=hub_catalog(), iam_report=report, iam_analysis="block").passed


def test_custom_checks_run_only_on_kits_and_plans_and_name_the_denied_list():
    with pytest.raises(ValueError):
        iam_report(subject_kind="ci_build")
    with pytest.raises(ValueError):
        checks.IamAnalysisReport(subject_kind="plan", subject_digest=DIGEST,
                                 checks_run=(checks.IamCheck.ACCESS_NOT_GRANTED,))


def test_iam_analysis_value_is_read_by_name_and_fails_closed(monkeypatch):
    assert checks.iam_analysis_value("report") == "report"
    assert checks.iam_analysis_value("off") == "block"
    monkeypatch.setenv("AIGP_HARDENING_MODE", "demo")  # the bundle's edition sets it, never hardening.toml
    assert checks.iam_analysis_value(None) == "block"


class Reader:
    """Fake pinned-object reader that returns fixed content and records pins."""
    def __init__(self, content):
        self.content, self.reads = content, []

    def read(self, pin):
        """Record the pin and return the content."""
        self.reads.append(pin)
        return self.content


def head_for(content, digest=DIGEST):
    """A hub bundle head whose catalog pin matches the content's SHA-256."""
    pin = lambda sha: ObjectPin(key=f"control-bundles/{sha}.json", version_id="v1", sha256=sha)  # noqa: E731
    sha = hashlib.sha256(content).hexdigest()
    return ControlBundleHead.model_construct(scope_ref="scope:hub", bundle_digest=digest, catalog=pin(sha))


def test_the_catalog_is_read_from_the_head_pin_and_checked():
    content = hub_catalog().model_dump_json().encode()
    assert checks.catalog_from_head(head_for(content), Reader(content)).bundle_digest == DIGEST
    with pytest.raises(ValueError, match="pin"):
        checks.catalog_from_head(head_for(content), Reader(content + b" "))
    with pytest.raises(ValueError, match="another bundle"):
        checks.catalog_from_head(head_for(content, digest="sha256:" + "b" * 64), Reader(content))
    assert checks.catalog_from_head(None, Reader(content)) is None


def refusing_writes(*_args, **_kwargs):
    """Fail the test if anything writes Console state."""
    raise AssertionError("a review wrote Console state")


@pytest.fixture
def state(monkeypatch):
    monkeypatch.setenv("AWS_REGION", "us-west-2")
    monkeypatch.setenv("AIGP_HARDENING_MODE", "demo")
    for name in ("AIGP_AGENTS_GATEWAY_URL", "AIGP_AGENTS_EVALUATIONS", "AIGP_AGENTS_GUARDRAIL_ID",
                 "AIGP_CONSOLE_ASSISTANT_REGION", "AIGP_IAM_ANALYSIS", "AIGP_CONTROL_BUNDLE_BUCKET"):
        monkeypatch.delenv(name, raising=False)
    value = ConsoleState()
    apply_adoption_bundle(value, adoption_factory())
    for ref in ("candidate:probe", "candidate:second"):
        value.candidates[ref] = candidate(ref=ref)
    value.persist_transaction = refusing_writes
    return value


def snapshot(state):
    """Digest of the Console state tables, to prove a call wrote nothing."""
    return _digest({field.name: {key: item.model_dump(mode="json") if hasattr(item, "model_dump") else repr(item)
                                 for key, item in getattr(state, field.name).items()}
                    for field in dataclasses.fields(state) if isinstance(getattr(state, field.name), dict)})


def test_a_bundle_event_rechecks_every_open_candidate_with_zero_writes(state):
    before = snapshot(state)
    state.archives["candidate:second"] = object()
    reviews = checks.recheck_open_candidates(state, hub=hub_catalog())
    assert set(reviews) == {"candidate:probe"} and not reviews["candidate:probe"].passed  # no IAM report: unknown
    del state.archives["candidate:second"]
    assert set(checks.recheck_open_candidates(state, hub=None)) == {"candidate:probe", "candidate:second"}
    assert snapshot(state) == before


def text(value):
    """A Converse response whose only content is the given text."""
    return {"output": {"message": {"role": "assistant", "content": [{"text": value}]}}, "stopReason": "end_turn",
            "usage": {"inputTokens": 1, "outputTokens": 1, "totalTokens": 2}}


class RecordedModel:
    """Recorded model that returns queued responses and keeps each invocation."""
    def __init__(self, *responses):
        self.responses, self.invocations = list(responses), []

    def invoke(self, invocation):
        """Record the invocation and return the next queued response."""
        self.invocations.append(invocation)
        return InferenceResponse(target=invocation.target, output=self.responses.pop(0))


@pytest.fixture
def client(state, monkeypatch):
    content = hub_catalog().model_dump_json().encode()
    state.control_bundle_heads["scope:hub"] = head_for(content)
    model = RecordedModel()
    real_run = aigp_agents.run
    monkeypatch.setattr(aigp_agents, "run", lambda *args, **kwargs: real_run(*args, invoker=model, **kwargs))
    principal = ConsolePrincipal(
        identity=PrincipalIdentity(principal_type=PrincipalType.HUMAN, subject_key="actor:builder",
                                   identity_provider="local", security_domain_id="security-domain:reference"),
        actions=frozenset({"build:read", "execute:read"}), scope_refs=frozenset({"application:reference"}))
    scopes = []

    def authorize_scope(_principal, action, scope_ref):
        scopes.append((action, scope_ref))
        if scope_ref != "application:reference":
            raise HTTPException(403, "out of scope")

    app = FastAPI()
    app.include_router(build_review_router(state, authorize_scope, reader=Reader(content)))
    app.dependency_overrides[resolve_principal] = lambda: principal
    return TestClient(app), model, scopes


def body(**changes):
    """A build review request body with field overrides."""
    return {"candidate_ref": "candidate:probe", "hub_scope_ref": "scope:hub",
            "iam_report": json.loads(iam_report().model_dump_json()), **changes}


def test_the_review_routes_iam_analysis_is_the_hub_heads_edition(client, monkeypatch, hub_edition):
    """T10.4: IamAnalysis comes from the verified hub head's edition; the Lambda env copy is ignored."""
    http, _model, _scopes = client
    monkeypatch.setenv("AIGP_IAM_ANALYSIS", "block")
    hub_edition["IamAnalysis"] = "report"
    assert http.post("/v1/build/reviews", json=body()).json()["review"]["iam_analysis"] == "report"
    hub_edition.clear()
    response = http.post("/v1/build/reviews", json=body())
    assert response.status_code == 409 and "IamAnalysis" in response.text  # a head without it refuses


def test_the_deterministic_review_route_reads_the_head_catalog(client, state):
    http, model, scopes = client
    response = http.post("/v1/build/reviews", json=body())
    assert response.status_code == 200 and response.json()["passed"] is True
    assert response.json()["proposal"] is None and model.invocations == []
    assert scopes == [("build:read", "application:reference")]
    assert http.post("/v1/build/reviews", json=body(candidate_ref="candidate:none")).status_code == 404


@pytest.mark.parametrize(("agent", "persona"), [("build_review", "build"), ("iam_review", "build"),
                                                ("iam_review", "execute")])
def test_each_agent_returns_a_parsed_proposal_with_zero_state_writes(client, state, agent, persona):
    http, model, _scopes = client
    model.responses.append(text(json.dumps(ANSWER)))
    before = snapshot(state)
    response = http.post("/v1/build/reviews", json=body(agent=agent, persona=persona))
    assert response.status_code == 200, response.text
    proposal = aigp_agents.Proposal.model_validate(response.json()["proposal"])
    assert proposal.status == "proposed" and proposal.prompt_version == aigp_agents.load_agent(agent).prompt.version
    assert snapshot(state) == before
    sent = json.dumps(model.invocations[0].payload)
    assert "Never write" in sent and "hub:gate:tests" in sent


@pytest.mark.parametrize(("agent", "drafted"), [
    ("build_review", {"model_ids": ["gpt-unknown"]}),
    ("build_review", {"mcp_server_ids": ["not-registered"]}),
    ("iam_review", {"actions": ["iam:CreateUser"]}),
    ("iam_review", {"actions": ["s3:*"]}),
    ("iam_review", {"grant": "admin"}),
])
def test_a_proposal_outside_the_catalog_or_denied_actions_is_refused(client, state, agent, drafted):
    http, model, _scopes = client
    model.responses.append(text(json.dumps({**ANSWER, "proposed_configuration": drafted})))
    before = snapshot(state)
    response = http.post("/v1/build/reviews", json=body(agent=agent))
    assert response.status_code == 422 and response.json()["detail"]["reasons"]
    assert snapshot(state) == before


def test_an_in_catalog_least_privilege_draft_is_returned(client):
    http, model, _scopes = client
    model.responses.append(text(json.dumps({**ANSWER, "proposed_configuration": {"actions": ["s3:GetObject"]}})))
    response = http.post("/v1/build/reviews", json=body(agent="iam_review"))
    assert response.status_code == 200 and response.json()["proposal"]["proposed_configuration"] == {
        "actions": ["s3:GetObject"]}


def test_the_agents_serve_only_their_personas(client):
    http, _model, _scopes = client
    assert http.post("/v1/build/reviews", json=body(agent="build_review", persona="execute")).status_code == 403


def test_both_configs_are_active_versioned_and_read_only():
    fields = {field.name for field in dataclasses.fields(ConsoleState)}
    for agent_id in ("build_review", "iam_review"):
        config = aigp_agents.load_agent(agent_id)
        assert (config.status, config.owner_package) == ("active", "BLD-4")
        assert config.prompt.version.split("@")[0] == agent_id and config.prompt.version.split("@")[1].isdigit()
        assert config.tools == ("read_records",) and set(config.read_tables) <= fields - {"idempotency", "approvals"}
        assert any("write" in item for item in config.never)


def test_the_recheck_reads_iam_analysis_from_the_hub_head_and_never_the_env(state, monkeypatch):
    from aigp_console_api import control_bundles

    monkeypatch.setenv("AIGP_IAM_ANALYSIS", "report")
    monkeypatch.setattr(control_bundles, "hub_edition_value", lambda name: {"IamAnalysis": "report"}[name])
    assert {item.iam_analysis for item in checks.recheck_open_candidates(state, hub=None).values()} == {"report"}

    def unset(name):
        raise control_bundles.EditionValueUnset(name)

    monkeypatch.setattr(control_bundles, "hub_edition_value", unset)
    assert {item.iam_analysis for item in checks.recheck_open_candidates(state, hub=None).values()} == {"block"}
