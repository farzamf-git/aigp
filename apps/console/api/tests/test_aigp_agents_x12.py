"""Local and isolated rungs for the five X-12 AIGP agents and the two preview hooks (plan WP X-12)."""
import dataclasses
import importlib.util
import json
import sys
from pathlib import Path

import pytest
from botocore.exceptions import ClientError

from agentic_harness.shared.contracts.inference import InferenceResponse
from aigp_console_api import aigp_agents
from aigp_console_api.adoption import apply_adoption_bundle
from aigp_console_api.aigp_agents import devops_agent, security_review
from aigp_console_api.providers.aws.reference import adoption_factory
from aigp_console_api.services import _digest
from aigp_console_api.state import ConsoleState

AGENTS = {"policy_drafting": "control", "contradiction_check": "control", "evidence_review": "releases",
          "deployment_planning": "execute", "observability_triage": "health"}
SCOPE = aigp_agents.Scope(application_ref="application:reference", environment="environment:reference")
_SPEC = importlib.util.spec_from_file_location(
    "x12_hosting", Path(__file__).resolve().parents[4] / "apps/console/infra/tools/host.py")
hosting = importlib.util.module_from_spec(_SPEC)
sys.modules[_SPEC.name] = hosting
_SPEC.loader.exec_module(hosting)
CONFIG = hosting.environment_config("np")  # np.toml owns the Region; the hub owns the CD stages
REGION, STAGES = CONFIG["region"], hosting.sibling_tool("live_state").cd_stages(CONFIG)
ANSWER = {"summary": "Two hub rules may conflict with the spoke draft.", "recommendations": ["Check rule A."],
          "proposed_configuration": {}}


def text(value):
    """A Converse response whose only content is the given text."""
    return {"output": {"message": {"role": "assistant", "content": [{"text": value}]}}, "stopReason": "end_turn",
            "usage": {"inputTokens": 1, "outputTokens": 1, "totalTokens": 2}}


def tool_use(name, **arguments):
    """A Converse response that asks for one tool call."""
    return {"output": {"message": {"role": "assistant", "content": [
        {"toolUse": {"toolUseId": f"call-{name}", "name": name, "input": arguments}}]}}, "stopReason": "tool_use"}


class RecordedModel:
    """Recorded model that returns queued responses and keeps each invocation."""
    def __init__(self, *responses):
        self.responses, self.invocations = list(responses), []

    def invoke(self, invocation):
        """Record the invocation and return the next queued response."""
        self.invocations.append(invocation)
        return InferenceResponse(target=invocation.target, output=self.responses.pop(0))


def refusing_writes(*_args, **_kwargs):
    """Fail the test if anything writes Console state."""
    raise AssertionError("an agent wrote Console state")


@pytest.fixture
def state(monkeypatch):
    monkeypatch.setenv("AWS_REGION", "us-west-2")
    monkeypatch.setenv("AIGP_HARDENING_MODE", "demo")
    for name in ("AIGP_AGENTS_GATEWAY_URL", "AIGP_AGENTS_EVALUATIONS", "AIGP_AGENTS_GUARDRAIL_ID",
                 "AIGP_CONSOLE_ASSISTANT_REGION", "AIGP_DEVOPS_AGENT_SPACE_ID", "AIGP_SECURITY_AGENT_SPACE_ID"):
        monkeypatch.delenv(name, raising=False)
    value = ConsoleState()
    apply_adoption_bundle(value, adoption_factory())
    value.persist_transaction = refusing_writes
    return value


def snapshot(state):
    """Digest of the Console state tables, to prove a call wrote nothing."""
    return _digest({field.name: {key: item.model_dump(mode="json") if hasattr(item, "model_dump") else repr(item)
                                 for key, item in getattr(state, field.name).items()}
                    for field in dataclasses.fields(state) if isinstance(getattr(state, field.name), dict)})


def run(agent_id, state, model, **kwargs):
    """Run one helper agent on the test scope with its default persona."""
    return aigp_agents.run(agent_id, persona=kwargs.pop("persona", AGENTS[agent_id]), scope=SCOPE,
                           message="Review this", tables_state=state, invoker=model, **kwargs)

PROMPT_VERSION = {"evidence_review": 2}  # T7.9 revised the evidence model prompt; the others are still @1


def test_the_five_configs_are_active_versioned_and_read_only():
    fields = {field.name for field in dataclasses.fields(ConsoleState)}
    for agent_id in AGENTS:
        config = aigp_agents.load_agent(agent_id)
        assert (config.status, config.owner_package, config.prompt.version) == ("active", "X-12", f"{agent_id}@{PROMPT_VERSION.get(agent_id, 1)}")
        assert set(config.read_tables) <= fields - {"idempotency", "approvals", "worker_documents"}
        assert set(config.tools) <= {"read_records", "devops_recommendations"}
        assert config.max_tool_calls == len(config.read_tables) + 1 + ("devops_recommendations" in config.tools)
    assert "deterministic" in " ".join(aigp_agents.load_agent("contradiction_check").never)


@pytest.mark.parametrize("agent_id", AGENTS)
def test_each_agent_returns_a_parsed_proposal_with_zero_state_writes(state, agent_id):
    before = snapshot(state)
    table = aigp_agents.load_agent(agent_id).read_tables[0]
    model = RecordedModel(tool_use("read_records", table=table), text(json.dumps(ANSWER)))
    proposal = run(agent_id, state, model)
    assert isinstance(proposal, aigp_agents.Proposal) and proposal.status == "proposed"
    assert proposal.prompt_version == f"{agent_id}@{PROMPT_VERSION.get(agent_id, 1)}" and proposal.model_ref == "us.anthropic.claude-haiku-5-5"
    assert snapshot(state) == before
    system = model.invocations[0].payload["system"][0]["text"]
    assert "application application:reference" in system and "Never " in system


@pytest.mark.parametrize("agent_id", AGENTS)
def test_a_tool_outside_the_allowlist_is_refused(state, agent_id):
    before = snapshot(state)
    with pytest.raises(aigp_agents.InvalidProposal):
        run(agent_id, state, RecordedModel(tool_use("apply_configuration", patch={"grant": "*"}),
                                           text(json.dumps(ANSWER))))
    assert snapshot(state) == before


@pytest.mark.parametrize("verdict", [{"passed": True}, {"verdict": "pass"}, {"decision": "allow"}])
def test_contradiction_check_cannot_return_a_pass(state, verdict):
    # Unknown never passes: the proposal schema has no verdict field, so a verdict is an invalid answer.
    with pytest.raises(aigp_agents.InvalidProposal):
        run("contradiction_check", state, RecordedModel(text(json.dumps({**ANSWER, **verdict}))))


def test_deployment_planning_takes_its_own_max_tokens_and_a_truncated_answer_is_typed(state):
    # np 2026-12-10: the profile's 1200 tokens cut the plan off and Strands' MaxTokensReachedException became a 500.
    model = RecordedModel(text(json.dumps(ANSWER)))
    run("deployment_planning", state, model)
    assert model.invocations[0].payload["inferenceConfig"]["maxTokens"] == 4000
    for agent in ("contradiction_check", "evidence_review", "policy_drafting"):  # np r3-a, r4-c: 1200 cut them off
        model = RecordedModel(text(json.dumps(ANSWER)))
        run(agent, state, model)
        assert model.invocations[0].payload["inferenceConfig"]["maxTokens"] == 4000
    assert aigp_agents.load_agent("build_review").max_tokens == 4000  # np r4-a 2026-12-11: 1200 cut it off too


READERS = [name for name in aigp_agents.agent_ids() if "read_records" in aigp_agents.load_agent(name).tools]


@pytest.mark.parametrize("agent_id", READERS)
def test_every_reading_agent_may_read_each_table_plus_one_keyed_read_within_budget(state, agent_id):
    # np r4-a, r4-c (2026-12-11) and r6-a (2026-12-14): hand-set budgets refused reads the prompt invited (502).
    config = aigp_agents.load_agent(agent_id)
    reads = [tool_use("read_records", table=table) for table in config.read_tables]
    reads.append(tool_use("read_records", table=config.read_tables[0], key="reference"))
    answer = text(json.dumps(ANSWER))
    assert aigp_agents.run(agent_id, persona=config.personas[0], scope=SCOPE, message="Review this",
                           tables_state=state, invoker=RecordedModel(*reads, answer)).summary
    with pytest.raises(aigp_agents.InvalidProposal, match=f"budget {config.max_tool_calls}"):
        aigp_agents.run(agent_id, persona=config.personas[0], scope=SCOPE, message="Review this",
                        tables_state=state, invoker=RecordedModel(*reads, *[reads[0]] * (config.max_tool_calls - len(reads) + 1), answer))


def test_adding_a_readable_table_raises_the_budget():
    config = aigp_agents.load_agent("policy_drafting")
    wider = type(config).model_validate({**config.model_dump(), "read_tables": [*config.read_tables, "systems"]})
    assert wider.max_tool_calls == config.max_tool_calls + 1 == len(config.read_tables) + 2


def test_a_tool_budget_in_the_toml_is_refused():
    config = aigp_agents.load_agent("policy_drafting")
    with pytest.raises(ValueError, match="max_tool_calls"):
        type(config).model_validate({**config.model_dump(), "max_tool_calls": 5})


def test_a_truncated_deployment_plan_is_typed(state):
    truncated = {**text('{"summary": "Stage dev'), "stopReason": "max_tokens"}
    with pytest.raises(aigp_agents.AnswerTruncated, match="MaxTokensReachedException"):
        run("deployment_planning", state, RecordedModel(truncated))


def test_observability_triage_may_read_its_four_tables_and_the_devops_agent(state):
    fake = devops_agent.FakeDevOpsAgentProvider(())
    tables = aigp_agents.load_agent("observability_triage").read_tables
    model = RecordedModel(*(tool_use("read_records", table=table) for table in tables),
                          tool_use("devops_recommendations", limit=3), text(json.dumps(ANSWER)))
    assert run("observability_triage", state, model, devops=fake).status == "proposed" and fake.calls == 1


def test_agents_refuse_personas_they_do_not_serve(state):
    with pytest.raises(aigp_agents.AgentRefused):
        run("policy_drafting", state, RecordedModel(), persona="build")


def test_observability_triage_reads_the_devops_agent_through_the_fake(state):
    fake = devops_agent.FakeDevOpsAgentProvider((devops_agent.DevOpsRecommendation(
        recommendation_id="rec-1", title="Raise the Lambda timeout"),))
    model = RecordedModel(tool_use("devops_recommendations", limit=3), text(json.dumps(ANSWER)))
    assert run("observability_triage", state, model, devops=fake).status == "proposed"
    assert fake.calls == 1 and "rec-1" in json.dumps(model.invocations[1].payload["messages"][-1])


def test_devops_agent_unavailable_is_recorded_in_demo_and_fails_closed_in_production(state, monkeypatch):
    fake = devops_agent.FakeDevOpsAgentProvider(None)
    model = RecordedModel(tool_use("devops_recommendations"), text(json.dumps(ANSWER)))
    assert run("observability_triage", state, model, devops=fake).status == "proposed"
    assert "devops_agent_unavailable" in json.dumps(model.invocations[1].payload["messages"][-1])
    monkeypatch.setenv("AIGP_HARDENING_MODE", "production")
    with pytest.raises(security_review.PreviewUnavailable):
        run("observability_triage", state, RecordedModel(tool_use("devops_recommendations"), text(json.dumps(ANSWER))),
            devops=fake)


class Failing:
    """Client stub whose every call raises AccessDenied."""
    def __getattr__(self, _name):
        def call(**_kwargs):
            raise ClientError({"Error": {"Code": "AccessDeniedException", "Message": "preview"}}, "List")
        return call


@pytest.mark.parametrize("mode", ["demo", "production"])
@pytest.mark.parametrize("hook", ["security", "devops"])
def test_preview_adapters_fail_closed_in_production_and_record_unavailability_in_demo(monkeypatch, mode, hook):
    monkeypatch.setenv("AIGP_HARDENING_MODE", mode)
    providers = ([security_review.SecurityAgentReviewProvider(None),
                  security_review.SecurityAgentReviewProvider("space-1", client=Failing())] if hook == "security" else
                 [devops_agent.DevOpsAgentAdapter(None, None),
                  devops_agent.DevOpsAgentAdapter("space-1", "us-east-1", client=Failing())])
    for provider in providers:
        call = (lambda: security_review.review(provider, "job-1")) if hook == "security" else (
            lambda: devops_agent.triage(provider))
        if mode == "production":
            with pytest.raises(security_review.PreviewUnavailable):
                call()
        else:
            record = call()
            assert record.status == "unavailable"
            assert record.reason == ("security_review_unavailable" if hook == "security" else "devops_agent_unavailable")


def test_security_review_reads_findings_and_unavailable_is_never_clear(monkeypatch):
    monkeypatch.setenv("AIGP_HARDENING_MODE", "demo")

    class Client:
        def list_findings(self, **kwargs):
            assert kwargs == {"agentSpaceId": "space-1", "codeReviewJobId": "job-1", "maxResults": 50}
            return {"findingsSummaries": [{"findingId": "f-1", "name": "SQL injection", "riskLevel": "HIGH"}]}

    reviewed = security_review.review(security_review.SecurityAgentReviewProvider("space-1", client=Client()), "job-1")
    assert [item.finding_id for item in reviewed.findings] == ["f-1"] and not reviewed.clear
    fake = security_review.FakeSecurityReviewProvider({"job-2": ()})
    assert security_review.review(fake, "job-2").clear
    assert not security_review.review(fake, "unknown-job").clear
    assert security_review.SECURITY_AGENT_REGION == "us-east-1"


def test_registry_search_returns_records_and_fails_closed_on_a_registry_error(state):
    # DR40: the agent searches the stage's Agent Registry directly; any search error stops the answer.
    calls = []

    def found(query, stage, metadata, record_type):
        calls.append((query, stage, metadata, record_type))
        return [{"record_id": "rec000000001", "name": "probe-agent", "record_version": "7", "description": "Q&A"}]

    model = RecordedModel(tool_use("search_registry", query="docs agent", stage="dev", metadata={"risk_tier": "low"}),
                          text(json.dumps(ANSWER)))
    proposal = aigp_agents.run("registry_search", persona="build", scope=SCOPE, message="find a docs agent",
                               tables_state=state, invoker=model, registry_search=found)
    assert proposal.status == "proposed" and calls == [("docs agent", "dev", {"risk_tier": "low"}, None)]
    assert "rec000000001" in json.dumps(model.invocations[1].payload["messages"][-1])
    # Live 16 Nov: AIGP's agents are CUSTOM records; code maps AGENT to AGENT+CUSTOM (see the stubbed test below).
    assert "A2A agents and AIGP's own agents" in json.dumps(model.invocations[0].payload)

    def denied(*_args):
        raise aigp_agents.RegistrySearchUnavailable("registry_search_error: AccessDeniedException")

    with pytest.raises(aigp_agents.RegistrySearchUnavailable):
        aigp_agents.run("registry_search", persona="build", scope=SCOPE, message="find", tables_state=state,
                        invoker=RecordedModel(tool_use("search_registry", query="x", stage="dev"),
                                              text(json.dumps(ANSWER))), registry_search=denied)


def _stubbed_registry_search(monkeypatch, stub):
    """default_registry_search against a botocore Stubber; three stage registries are configured."""
    import boto3
    from botocore.stub import Stubber

    from agentic_harness.control_plane.registry.providers.aws.control import (
        AgentRegistryControlPlane,
    )
    from agentic_harness.control_plane.registry.providers.aws.discovery import (
        AgentCoreRegistryAdapter,
    )

    client = boto3.client("agent-registry", region_name=REGION, aws_access_key_id="x",
                          aws_secret_access_key="x")
    stubber = Stubber(client)
    stub(stubber)
    stubber.activate()
    stages = dict(zip(STAGES, ("devRegistry00001", "testRegistry0001", "prodRegistry0001"), strict=True))
    arns = ",".join(f"arn:aws:agent-registry:{REGION}:123456789012:registry/{rid}" for rid in stages.values())
    monkeypatch.setenv("AIGP_AGENT_REGISTRY_ARNS", arns)
    monkeypatch.setenv("AWS_REGION", REGION)
    monkeypatch.setattr(AgentRegistryControlPlane, "stage_registries", lambda self, value: stages)
    monkeypatch.setattr(AgentCoreRegistryAdapter, "_search_client",
                        lambda self: (client, "search_discoverable_registry_records"))
    return stubber


def test_registry_search_sends_one_registry_id_and_operator_filters(monkeypatch):
    from aigp_console_api.aigp_agents.runner import default_registry_search

    stubber = _stubbed_registry_search(monkeypatch, lambda stub: stub.add_response(
        "search_discoverable_registry_records", {"registryRecords": []},
        {"registryIds": ["testRegistry0001"], "searchQuery": "docs agent", "maxResults": 10,
         "filters": {"recordType": {"$eq": "MCP"}}}))
    assert default_registry_search("docs agent", "test", {}, "MCP") == []
    stubber.assert_no_pending_responses()


def test_an_agent_search_sends_agent_and_custom_and_returns_aigp_agents(monkeypatch):
    # Owner rule: code, not the model, decides that "agents" include AIGP's own CUSTOM kind aigp-agent records.
    from aigp_console_api.aigp_agents.runner import default_registry_search

    arn = f"arn:aws:agent-registry:{REGION}:123456789012:registry/devRegistry00001"
    when = "2026-11-16T00:00:00Z"

    def record(rid, name, record_type, descriptors):
        return {"registryArn": arn, "recordArn": f"{arn}/record/{rid}", "recordId": rid, "name": name,
                "recordType": record_type, "descriptors": descriptors, "recordVersion": "1", "status": "APPROVED",
                "createdAt": when, "updatedAt": when}

    records = [record("rec000000001", "aigp.ops_assistant", "CUSTOM",
                      {"custom": {"data": json.dumps({"kind": "aigp-agent", "agent_id": "ops_assistant"})}}),
               record("rec000000002", "aigp.gateway", "CUSTOM", {"custom": {"data": json.dumps({"kind": "gateway"})}})]
    stubber = _stubbed_registry_search(monkeypatch, lambda stub: stub.add_response(
        "search_discoverable_registry_records", {"registryRecords": records},
        {"registryIds": ["devRegistry00001"], "searchQuery": "ops agent", "maxResults": 10,
         "filters": {"recordType": {"$in": ["AGENT", "CUSTOM"]}}}))
    found = default_registry_search("ops agent", "dev", {}, "agent")
    stubber.assert_no_pending_responses()
    assert [(item["name"], item["record_type"]) for item in found] == [("aigp.ops_assistant", "CUSTOM")]


def test_registry_search_error_carries_the_aws_code_and_message(monkeypatch):
    from aigp_console_api.aigp_agents.runner import default_registry_search

    _stubbed_registry_search(monkeypatch, lambda stub: stub.add_client_error(
        "search_discoverable_registry_records", "ValidationException", "searchQuery is too long"))
    with pytest.raises(aigp_agents.RegistrySearchUnavailable, match=r"ValidationException.*searchQuery is too long"):
        default_registry_search("docs agent", "dev", {}, None)
