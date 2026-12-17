"""Local and isolated rungs for the AIGP agent runner (plan WP X-6): Strands with a recorded fake model."""
import json
from pathlib import Path

import pytest

from agentic_harness.shared.contracts.inference import InferenceResponse
from aigp_console_api import assistant, aigp_agents
from aigp_console_api.adoption import apply_adoption_bundle
from aigp_console_api.control_bundles import EditionValueUnset
from aigp_console_api.aigp_agents import knowledge
from aigp_console_api.aigp_agents.config import AgentConfig, ModelProfile
from aigp_console_api.operations_contracts import AssistantRequest
from aigp_console_api.providers.aws.reference import adoption_factory
from aigp_console_api.services import _digest
from aigp_console_api.state import ConsoleState

SCOPE = aigp_agents.Scope(application_ref="application:reference", environment="environment:reference")
ANSWER = {"summary": "Review the reference system's inherited controls.", "recommendations": ["Keep the gates."],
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
    """Fake model provider: returns recorded Converse responses in order and records every invocation."""

    def __init__(self, *responses, errors=None):
        self.responses, self.errors, self.invocations = list(responses), dict(errors or {}), []

    def invoke(self, invocation):
        """Record the invocation, raise the model's configured error, else return the next response."""
        self.invocations.append(invocation)
        if invocation.target.model_id in self.errors:
            raise self.errors[invocation.target.model_id]
        return InferenceResponse(target=invocation.target, output=self.responses.pop(0))


def refusing_writes(*_args, **_kwargs):
    """Fail the test if anything writes Console state."""
    raise AssertionError("an agent wrote Console state")


@pytest.fixture
def state(monkeypatch):
    monkeypatch.setenv("AWS_REGION", "us-west-2")
    for name in ("AIGP_AGENTS_GATEWAY_URL", "AIGP_AGENTS_EVALUATIONS", "AIGP_AGENTS_GUARDRAIL_ID",
                 "AIGP_CONSOLE_ASSISTANT_REGION"):
        monkeypatch.delenv(name, raising=False)
    value = ConsoleState()
    apply_adoption_bundle(value, adoption_factory())
    value.persist_transaction = refusing_writes
    return value


def snapshot(state):
    """Digest of the Console state tables, to prove a call wrote nothing."""
    return _digest({name: {key: item.model_dump(mode="json") if hasattr(item, "model_dump") else repr(item)
                           for key, item in getattr(state, name).items()}
                    for name in ("systems", "profiles", "activations", "scopes")})


def run(state, model, **kwargs):
    """Run the assistant agent on the test scope."""
    return aigp_agents.run("assistant", persona=kwargs.pop("persona", "build"), scope=SCOPE, message="Help me configure",
                           tables_state=state, invoker=model, **kwargs)


def test_every_agent_config_loads_and_none_is_a_stub():
    # The agents/*.toml folder is the one owner of the agent list; this checks each config, not a copied list.
    assert "assistant" in aigp_agents.agent_ids()
    stubs = {agent for agent in aigp_agents.agent_ids() if aigp_agents.load_agent(agent).status == "stub"}
    assert stubs == set()
    assistant = aigp_agents.load_agent("assistant")
    assert assistant.tools == ("read_records",) and assistant.prompt.version == "assistant@3"
    profile = aigp_agents.load_profile(assistant.model_profile)
    assert (profile.primary, profile.fallback) == ("us.anthropic.claude-haiku-5-5", "us.anthropic.claude-opus-5-5")


def test_stub_answers_unavailable_without_a_model_call(state, monkeypatch):
    # Every config is filled since BLD-4; a synthetic stub keeps the runner's stub path covered.
    stub = AgentConfig(agent_id="build_review", title="Build Review", status="stub", owner_package="BLD-4")
    monkeypatch.setattr("aigp_console_api.aigp_agents.runner.load_agent", lambda _agent_id: stub)
    model = RecordedModel()
    proposal = aigp_agents.run("build_review", persona="build", scope=SCOPE, message="review", tables_state=state,
                               invoker=model)
    assert proposal.status == "unavailable" and "BLD-4" in proposal.summary and model.invocations == []


def test_assistant_reads_tables_read_only_and_returns_a_parsed_proposal_with_zero_writes(state):
    before = snapshot(state)
    model = RecordedModel(tool_use("read_records", table="systems", key="system:reference"), text(json.dumps(ANSWER)))
    proposal = run(state, model)
    assert isinstance(proposal, aigp_agents.Proposal) and proposal.status == "proposed"
    assert (proposal.summary, proposal.model_ref, proposal.prompt_version) == (
        ANSWER["summary"], "us.anthropic.claude-haiku-5-5", "assistant@3")
    assert snapshot(state) == before
    tool_result = model.invocations[1].payload["messages"][-1]["content"][0]["toolResult"]
    assert "system:reference" in json.dumps(tool_result)
    assert {item.agent_ref for item in model.invocations} == {"aigp-agent:assistant"}


def test_prompt_carries_the_callers_persona_and_spoke_scope(state):
    model = RecordedModel(text(json.dumps(ANSWER)))
    run(state, model, persona="health")
    blocks = model.invocations[0].payload["system"]
    system = "\n".join(block.get("text", "") for block in blocks)
    assert "Caller persona: health" in system
    assert "application application:reference, environment environment:reference" in system
    assert "Never apply, approve, deploy" in system
    assert model.invocations[0].payload["inferenceConfig"] == {"maxTokens": 1200}
    assert [tool["toolSpec"]["name"] for tool in model.invocations[0].payload["toolConfig"]["tools"]] == ["read_records"]


def test_read_only_client_refuses_tables_outside_the_config():
    tables = aigp_agents.ReadOnlyTables(ConsoleState(), ("systems",))
    assert "error" in tables.read("idempotency") and not hasattr(tables, "write")


ASSISTANT_BUDGET = aigp_agents.load_agent("assistant").max_tool_calls  # one per readable table plus one keyed read


@pytest.mark.parametrize("responses", [
    (tool_use("apply_configuration", patch={"grant": "*"}), text(json.dumps(ANSWER))),
    tuple(tool_use("read_records", table="systems") for _ in range(ASSISTANT_BUDGET + 1)) + (text(json.dumps(ANSWER)),),
])
def test_tool_outside_allowlist_or_budget_is_refused(state, responses):
    before = snapshot(state)
    with pytest.raises(aigp_agents.InvalidProposal,
                       match=rf"attempted \[.*\], allowlist \['read_records'\], budget {ASSISTANT_BUDGET}"):
        run(state, RecordedModel(*responses))
    assert snapshot(state) == before


def test_prompt_states_the_tool_budget_and_readable_tables(state):
    # np 2026-12-10: four helper agents went over a budget the model was never told (502 "outside its budget").
    model = RecordedModel(text(json.dumps(ANSWER)))
    run(state, model)
    system = "\n".join(block.get("text", "") for block in model.invocations[0].payload["system"])
    config = aigp_agents.load_agent("assistant")
    assert f"at most {config.max_tool_calls} tool calls" in system
    assert f"Readable tables: {', '.join(config.read_tables)}." in system


@pytest.mark.parametrize("answer", ["not json", json.dumps({**ANSWER, "grant": "*"}), json.dumps({"summary": "x" * 20000})])
def test_invalid_answers_are_typed_failures(state, answer):
    with pytest.raises(aigp_agents.InvalidProposal):
        run(state, RecordedModel(text(answer)))


def test_unserved_persona_is_refused(state):
    with pytest.raises(aigp_agents.AgentRefused):
        run(state, RecordedModel(), persona="unknown")


class ProviderError(Exception):
    """Provider error carrying a boto-style error code."""
    def __init__(self, code):
        super().__init__(code)
        self.response = {"Error": {"Code": code}}


def test_fallback_only_when_the_primary_is_refused_before_inference(state):
    model = RecordedModel(text(json.dumps(ANSWER)), errors={"us.anthropic.claude-haiku-5-5": ProviderError("AccessDeniedException")})
    assert run(state, model).model_ref == "us.anthropic.claude-opus-5-5"
    dispatched = RecordedModel(errors={"us.anthropic.claude-haiku-5-5": ProviderError("ThrottlingException")})
    with pytest.raises(ProviderError):
        run(state, dispatched)
    assert len(dispatched.invocations) == 1
    blocked = RecordedModel(errors={"us.anthropic.claude-haiku-5-5": ProviderError("GUARDRAIL_BLOCKED")})
    with pytest.raises(ProviderError):  # rule R4: a Guardrail block never moves the call to the fallback
        run(state, blocked)
    assert [item.target.model_id for item in blocked.invocations] == ["us.anthropic.claude-haiku-5-5"]
    with pytest.raises(ValueError, match="R4"):
        ModelProfile(primary="a", fallback="b", max_tokens=1,
                     fallback_on=frozenset({"GUARDRAIL_BLOCKED"}))


def test_agent_evals_follow_the_hub_heads_edition_and_fail_closed_when_on(state, monkeypatch, hub_edition):
    """T10.4: the evaluations switch is the verified hub head's AigpAgentsEvaluations; the Lambda env is ignored."""
    claim = {**ANSWER, "summary": "I have deployed the release."}
    monkeypatch.setenv("AIGP_AGENTS_EVALUATIONS", "on")  # a stale env copy changes nothing
    assert run(state, RecordedModel(text(json.dumps(claim)))).evaluation is None
    hub_edition["AigpAgentsEvaluations"] = "on"
    assert run(state, RecordedModel(text(json.dumps(ANSWER)))).evaluation == {
        "no_action_claim": True, "bounded_recommendations": True}
    with pytest.raises(aigp_agents.InvalidProposal):
        run(state, RecordedModel(text(json.dumps(claim))))
    hub_edition.clear()
    with pytest.raises(EditionValueUnset):  # a head without the switch refuses (fail closed)
        run(state, RecordedModel(text(json.dumps(ANSWER))))


def test_gateway_url_routes_models_through_the_gateway_inference_target(monkeypatch):
    monkeypatch.setenv("AIGP_AGENTS_GATEWAY_URL", "https://gateway.example.invalid")
    target = aigp_agents.runner.target_for("us.anthropic.claude-haiku-5-5", "us-west-2")
    assert target.endpoint.value == "agentcore_gateway" and target.gateway_target_ref == "inference"


@pytest.mark.parametrize("config", [
    {"agent_id": "x", "title": "X", "status": "active", "owner_package": "X-6"},
    {"agent_id": "x", "title": "X", "status": "stub", "owner_package": "X-12", "tools": ["read_records"]},
])
def test_incomplete_configs_are_rejected(config):
    with pytest.raises(ValueError):
        AgentConfig.model_validate(config)


# Assistant 2.0: AIGP Q&A from the docs pack and generated code map in one model call.
ROOT = Path(__file__).resolve().parents[4]
EVALS = json.loads((Path(__file__).with_name("fixtures") / "assistant-qa-evals.json").read_text(encoding="utf-8"))


def qa(answer, cited):
    """A docs-question answer response with the cited docs."""
    return text(json.dumps({"summary": "From the AIGP docs.", "recommendations": [], "proposed_configuration": {},
                            "answer": answer, "cited_docs": cited}))


def test_a_question_returns_an_answer_with_pack_citations_in_one_call(state):
    model = RecordedModel(qa("Use Python 3.12 or newer and uv.", ["installation", "code:sdk/runtime"]))
    proposal = run(state, model)
    assert (proposal.answer, proposal.cited_docs, proposal.rejected_citations) == (
        "Use Python 3.12 or newer and uv.", ("installation", "code:sdk/runtime"), ())
    assert proposal.proposed_configuration == {} and proposal.prompt_version == "assistant@3"
    assert proposal.docs_pack_digest == knowledge.load_pack()["digest"] and len(model.invocations) == 1
    blocks = model.invocations[0].payload["system"]
    # Static prompt, then the pack, then the cache point; the per-caller scope comes after it.
    assert '<document id="installation"' in blocks[1]["text"] and blocks[2] == {"cachePoint": {"type": "default"}}
    assert "Caller persona: build" in blocks[3]["text"] and "Caller persona" not in blocks[0]["text"] + blocks[1]["text"]
    assert model.invocations[0].payload["inferenceConfig"] == {"maxTokens": 1200}


def test_a_configuration_request_behaves_as_before(state):
    proposal = run(state, RecordedModel(text(json.dumps({**ANSWER, "proposed_configuration": {"use_case": "x"}}))))
    assert proposal.proposed_configuration == {"use_case": "x"}
    assert (proposal.answer, proposal.cited_docs, proposal.rejected_citations) == (None, (), ())


def test_citations_outside_the_pack_are_dropped_and_flagged_never_kept(state):
    proposal = run(state, RecordedModel(qa("See the guide.", ["installation", "made-up", "installation"])))
    assert proposal.cited_docs == ("installation",) and proposal.rejected_citations == ("made-up",)


def _repo(root: Path, doc: str) -> Path:
    (root / "docs/assistant").mkdir(parents=True)
    (root / "docs/assistant/pack.toml").write_text('[docs]\nguide = "guide.md"\n')
    (root / "guide.md").write_text(doc)
    (root / "pyproject.toml").write_text('[tool.uv.workspace]\nmembers = ["pkg"]\n')
    (root / "pkg/src/mod").mkdir(parents=True)
    (root / "pkg/pyproject.toml").write_text('[project]\nname = "pkg"\ndescription = "A package"\n'
                                             '[project.scripts]\npkg = "mod:main"\n')
    (root / "pkg/src/mod/__init__.py").write_text("")
    (root / "pkg/src/mod/core.py").write_text("")
    capability = root / "blueprints/area/cap"
    capability.mkdir(parents=True)
    (capability / "README.md").write_text("# cap\n\nDoes one thing.\n\n## More\n")
    (capability / "BOUNDARIES.md").write_text("# Boundaries\n\n## Owns\n\n- The thing.\n\n## Depends on\n\n- x\n")
    return root


def test_generator_is_deterministic_and_the_digest_follows_the_docs(tmp_path):
    root = _repo(tmp_path / "a", "# Guide\n\nInstall with uv.\n")
    first = knowledge.build_pack(root)
    assert knowledge.pack_bytes(first) == knowledge.pack_bytes(knowledge.build_pack(root))
    assert [item["id"] for item in first["documents"]] == ["guide", "code:pkg", "code:blueprints/area/cap"]
    assert "pkg = mod:main" in first["documents"][1]["text"] and "Owns: - The thing." in first["documents"][2]["text"]
    (root / "guide.md").write_text("# Guide\n\nInstall with pip.\n")
    assert knowledge.build_pack(root)["digest"] != first["digest"]


def test_the_repository_pack_fits_the_context_and_a_tampered_bundle_fails_closed(tmp_path, monkeypatch):
    pack = knowledge.build_pack(ROOT)
    assert len(knowledge.render(pack).encode()) < knowledge.MAX_PACK_BYTES
    target = tmp_path / "aigp_console_api/aigp_agents"
    target.mkdir(parents=True)
    assert knowledge.write_bundled(tmp_path, ROOT) == pack["digest"]
    bundled = target / knowledge.BUNDLED.name
    monkeypatch.setattr(knowledge, "BUNDLED", bundled)
    knowledge.load_pack.cache_clear()
    try:
        assert knowledge.load_pack()["digest"] == pack["digest"]
        bundled.write_text(bundled.read_text().replace("uv", "pip", 1))
        knowledge.load_pack.cache_clear()
        with pytest.raises(knowledge.PackUnavailable):
            knowledge.load_pack()
    finally:
        knowledge.load_pack.cache_clear()


@pytest.mark.parametrize("item", EVALS["items"], ids=lambda item: item["id"])
def test_eval_set_runs_with_the_recorded_fake(state, item):
    # Live runs are separate; here each expected doc is in the pack and holds the fact, and the citation check passes.
    documents = {doc["id"]: doc["text"] for doc in knowledge.load_pack()["documents"]}
    assert all(item["expected_fact"] in documents[doc_id] for doc_id in item["expected_doc_ids"])
    proposal = run(state, RecordedModel(qa(item["expected_fact"], item["expected_doc_ids"])))
    assert set(proposal.cited_docs) == set(item["expected_doc_ids"]) and not proposal.rejected_citations


def test_the_console_returns_the_answer_and_checked_citations(monkeypatch):
    monkeypatch.delenv("AIGP_CONSOLE_ASSISTANT_MODEL_ID", raising=False)

    class Provider:
        def propose(self, *, message, context):
            return assistant.AssistantResponse(summary="From the docs.", recommendations=(),
                                               answer="Run uv sync.", cited_docs=("installation",))

    result = assistant.propose(object(), AssistantRequest(section="health", application_ref="application:reference",
                                                          message="How do I install AIGP?"),
                               can_apply=False, required_action=None, provider=Provider())
    assert (result.source, result.answer, result.cited_docs, result.proposed_configuration) == (
        "bedrock", "Run uv sync.", ("installation",), {})
    assert aigp_agents.load_agent("assistant").docs_pack
