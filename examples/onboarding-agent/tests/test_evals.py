"""The 10-item eval set on replay fixtures (5.6 pass bar); the live run is X-8."""

import json
from pathlib import Path

from evals.score import load_eval_set, run_evals
from onboarding_agent.agent import OnboardingAgent
from tests.fakes import MODEL, SETTINGS, STAGE, FakeGateway, FakeMemory, model_reply, tool_result

RECORDED = {item["id"]: item for item in json.loads(
    (Path(__file__).parents[1] / "evals/recorded.json").read_text(encoding="utf-8"))["items"]}
INFERENCE = {"maxTokens": SETTINGS.model_request.max_tokens}


def _ask(item):
    recorded = RECORDED[item["id"]]
    gateway = FakeGateway([tool_result(recorded["search_docs"]["results"])], [model_reply(recorded["model_text"])])
    return OnboardingAgent(SETTINGS, gateway, FakeMemory(), stage=STAGE).ask(
        item["question"], actor_id="eval", session_id=item["id"], request_id=item["id"])


def test_eval_set_meets_the_pass_bar_with_the_model_and_parameters_pinned():
    record = run_evals(_ask, model_arn=MODEL, inference=INFERENCE)
    assert record["passed"] and len(record["items"]) == 10
    assert record["model_arn"].endswith("us.anthropic.claude-haiku-5-5") and record["inference"] == INFERENCE


def test_the_bar_fails_when_one_item_cites_nothing_expected_or_two_facts_miss():
    data = load_eval_set()
    replies = {item["id"]: {"citations": item["expected_doc_ids"], "fact": item["expected_fact"]}
               for item in data["items"]}
    replies["q01"] = {**replies["q01"], "citations": ["other"]}
    assert not run_evals(lambda item: replies[item["id"]], model_arn="m", inference={})["passed"]
    replies["q01"] = {**replies["q01"], "citations": ["installation"], "fact": "wrong"}
    assert run_evals(lambda item: replies[item["id"]], model_arn="m", inference={})["passed"]
    replies["q02"] = {**replies["q02"], "fact": "wrong"}
    assert not run_evals(lambda item: replies[item["id"]], model_arn="m", inference={})["passed"]


def test_every_eval_document_is_in_the_manifest_and_unchanged():
    import hashlib

    root = Path(__file__).parents[1] / "data"
    manifest = json.loads((root / "manifest.json").read_text(encoding="utf-8"))
    known = {item["doc_id"] for item in manifest["documents"]}
    assert len(known) == 10 and manifest["classification"] == "internal-non-confidential"
    for item in manifest["documents"]:
        assert hashlib.sha256((root / item["key"]).read_bytes()).hexdigest() == item["sha256"]
    assert {doc for item in load_eval_set()["items"] for doc in item["expected_doc_ids"]} <= known
