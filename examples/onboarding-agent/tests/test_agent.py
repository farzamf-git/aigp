import json

import pytest
from agentic_harness.control_plane.gateway.errors import GatewayTargetError, GatewayThrottledError, InferenceError
from pydantic import ValidationError

from onboarding_agent.agent import AgentSettings, AnswerRejected, OnboardingAgent
from tests.fakes import DRILL, MODEL, SETTINGS, STAGE, FakeGateway, FakeMemory, model_reply, tool_result, with_drill

DOCS = [{"doc_id": "installation", "text": "Use Python 3.12 or newer and uv."}]
REPLY = json.dumps({"answer": "Python 3.12 or newer.", "citations": ["installation"], "fact": "3.12"})


def _agent(tools, replies, memory=None, settings=SETTINGS):
    gateway = FakeGateway(tools, replies)
    return OnboardingAgent(settings, gateway, memory or FakeMemory(), stage=STAGE), gateway


def test_answer_cites_retrieved_documents_and_both_calls_go_through_the_gateway():
    agent, gateway = _agent([tool_result(DOCS)], [model_reply(REPLY)])
    reply = agent.ask("Which Python?", actor_id="a", session_id="s", request_id="r1")
    assert reply["citations"] == ["installation"] and reply["fact"] == "3.12" and reply["request_id"] == "r1"
    assert "model_route" not in reply  # the Gateway's fallback is transparent: the client gets no indicator
    (tool, name, args, tool_opts), (model, kwargs, model_opts) = gateway.calls
    assert (tool, name, args) == ("tool", SETTINGS.search_tool, {"query": "Which Python?", "top_k": 4})
    assert model == "model" and kwargs["modelId"] == MODEL  # the stage alias, from the bundle only (R2)
    assert kwargs["inferenceConfig"] == {"maxTokens": 600}
    assert tool_opts == model_opts == {"application_job_id": "r1"}


def test_a_citation_of_a_document_not_retrieved_is_rejected():
    reply = json.dumps({"answer": "x", "citations": ["security"], "fact": None})
    agent, _ = _agent([tool_result(DOCS)], [model_reply(reply)])
    with pytest.raises(AnswerRejected, match="not given"):
        agent.ask("q", actor_id="a", session_id="s", request_id="r")
    agent, _ = _agent([tool_result(DOCS)], [model_reply("plain text, not JSON")])
    with pytest.raises(AnswerRejected, match="declared JSON"):
        agent.ask("q", actor_id="a", session_id="s", request_id="r")


def test_memory_follow_up_uses_the_earlier_turn_and_a_new_session_does_not():
    memory = FakeMemory()
    agent, gateway = _agent([tool_result(DOCS)] * 3, [model_reply(REPLY)] * 3, memory)
    agent.ask("first", actor_id="a", session_id="s1", request_id="r1")
    agent.ask("follow-up", actor_id="a", session_id="s1", request_id="r2")
    agent.ask("other", actor_id="a", session_id="s2", request_id="r3")
    turns = [call[1]["messages"] for call in gateway.calls if call[0] == "model"]
    assert [m["role"] for m in turns[1]] == ["user", "assistant", "user"]
    assert turns[1][0]["content"][0]["text"] == "first"
    assert len(turns[2]) == 1
    assert memory.events[("a", "s1")][1] == ("assistant", "Python 3.12 or newer.")


@pytest.mark.parametrize(
    ("tools", "models", "error"),
    [
        ([GatewayTargetError("target paused (HTTP 403; TARGET_DISABLED)")], [], "GatewayTargetError"),
        ([tool_result(DOCS)], [GatewayTargetError("hold refused: session budget (HTTP 402)")], "GatewayTargetError"),
        ([tool_result(DOCS)], [GatewayThrottledError("throttled (HTTP 429)")], "GatewayThrottledError"),
        ([tool_result(DOCS)], [InferenceError("gateway inference failed (HTTP 503)")], "InferenceError"),
    ],
)
def test_platform_refusals_are_returned_unchanged_with_the_request_id_and_never_retried(tools, models, error):
    memory = FakeMemory()
    agent, gateway = _agent(tools, models, memory)
    reply = agent.ask("q", actor_id="a", session_id="s", request_id="req-9")
    source = (tools + models)[len(gateway.calls) - 1]
    assert reply == {"refusal": str(source), "error_type": error, "request_id": "req-9"}
    # One attempt, never retried or switched here: the Gateway already walked its fallback chain (R4).
    assert len(gateway.calls) == len(tools) + len(models)
    assert memory.events == {}


def test_the_model_call_names_only_the_primary_and_a_forced_failure_requests_the_drill_alias():
    agent, gateway = _agent([tool_result(DOCS)] * 2, [model_reply(REPLY)] * 2, settings=with_drill())
    agent.ask("q", actor_id="a", session_id="s", request_id="r1")
    reply = agent.ask("q", actor_id="a", session_id="s2", request_id="r2", fail_primary=True)
    assert reply["fact"] == "3.12"  # the Gateway's fallback served; one model call each, never a client switch
    assert [call[1]["modelId"] for call in gateway.calls if call[0] == "model"] == [
        MODEL, DRILL]


def test_a_forced_failure_without_a_drill_alias_is_refused_before_any_gateway_call():
    agent, gateway = _agent([tool_result(DOCS)], [model_reply(REPLY)])  # the production profile: no drill
    reply = agent.ask("q", actor_id="a", session_id="s", request_id="r", fail_primary=True)
    assert reply["error_type"] == "FaultInjectionRefused" and gateway.calls == []


def test_a_malformed_tool_payload_fails_closed_as_a_refusal():
    agent, gateway = _agent([{"answer": "not a result list"}], [])
    reply = agent.ask("q", actor_id="a", session_id="s", request_id="r")
    assert reply["error_type"] == "GatewayError" and "payload shape" in reply["refusal"]
    assert [call[0] for call in gateway.calls] == ["tool"]


@pytest.mark.parametrize("alias", ["", "probe-*", "probe dev"])
def test_settings_accept_only_a_literal_stage_alias(alias):
    with pytest.raises(ValidationError):
        AgentSettings.model_validate(
            {**SETTINGS.model_dump(), "stage_models": {STAGE: {"model": alias, "drill": None}}})


def test_an_agent_without_its_stage_in_the_bundle_fails_closed_never_another_stages_alias():
    with pytest.raises(ValueError, match="no model aliases for stage 'probetest'"):
        OnboardingAgent(SETTINGS, FakeGateway([], []), FakeMemory(), stage="probetest")


def test_every_call_fits_controls_model_request_limits():
    """The agent shapes each call to the bundle's model_request, so the Gateway never refuses it for size."""
    limits = SETTINGS.model_request.model_copy(update={"document_chars": 10, "documents": 1, "history_turns": 2,
                                                       "history_turn_chars": 5, "max_tokens": 64})
    settings = SETTINGS.model_copy(update={"model_request": limits})
    memory = FakeMemory()
    for role, text in (("user", "first question"), ("assistant", "first answer"), ("user", "second question"),
                       ("assistant", "second answer")):
        memory.append("a", "s", role, text)
    long_docs = [{"doc_id": "installation", "text": "x" * 50}, {"doc_id": "other", "text": "y"}]
    agent, gateway = _agent([tool_result(long_docs)], [model_reply(REPLY)], memory=memory, settings=settings)
    agent.ask("Which Python?", actor_id="a", session_id="s", request_id="r1")
    (_, _, args, _), (_, kwargs, _) = gateway.calls
    assert args["top_k"] == 1 and kwargs["inferenceConfig"] == {"maxTokens": 64}
    *history, turn = kwargs["messages"]
    assert [item["content"][0]["text"] for item in history] == ["secon", "secon"] and len(history) == 2
    assert "x" * 10 + "\n" in turn["content"][0]["text"] and "x" * 11 not in turn["content"][0]["text"]
    assert "<doc id='other'>" not in turn["content"][0]["text"]


def test_a_request_turn_past_controls_limit_is_refused_before_any_model_call():
    limits = SETTINGS.model_request.model_copy(update={"request_turn_chars": 20})
    agent, gateway = _agent([tool_result(DOCS)], [], settings=SETTINGS.model_copy(update={"model_request": limits}))
    reply = agent.ask("Which Python?", actor_id="a", session_id="s", request_id="r1")
    assert reply["error_type"] == "RequestTooLarge" and [call[0] for call in gateway.calls] == ["tool"]


def test_a_system_prompt_past_controls_limit_refuses_the_agent():
    limits = SETTINGS.model_request.model_copy(update={"system_chars": 10})
    with pytest.raises(ValueError, match="model_request"):
        _agent([], [], settings=SETTINGS.model_copy(update={"model_request": limits}))
