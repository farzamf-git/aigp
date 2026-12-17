"""Content-free joins and exactly one terminal observation for assistant proposals."""

import hashlib
import json

import boto3
import pytest
from fastapi.testclient import TestClient

from aigp_console_api import assistant, aigp_agents, inference_observation
from aigp_console_api.adoption import apply_adoption_bundle
from aigp_console_api.main import create_app
from aigp_console_api.operations_contracts import AssistantRequest
from aigp_console_api.providers.aws.reference import adoption_factory
from aigp_console_api.state import ConsoleState

MODEL = aigp_agents.load_profile(aigp_agents.load_agent("assistant").model_profile).primary  # the owner, as assistant.py reads it
REGION = "us-west-2"
PRIVATE = "private-content-credential-principal-marker"
NATIVE_ID = "opaque-provider-id-private-marker"
REQUEST = AssistantRequest(section="health", application_ref="application:reference", message=PRIVATE)


class ProviderClient:
    def __init__(self, *, text=None, error=None):
        self.calls = []
        self.error = error
        self.text = text if text is not None else json.dumps({
            "summary": PRIVATE,
            "recommendations": [PRIVATE],
            "proposed_configuration": {},
        })

    def converse(self, **kwargs):
        self.calls.append(kwargs)
        if self.error is not None:
            raise self.error
        return {
            "output": {"message": {"role": "assistant", "content": [{"text": self.text}]}},
            "stopReason": "end_turn",
            "ResponseMetadata": {
                "RequestId": NATIVE_ID,
                "HTTPStatusCode": 200,
                "HTTPHeaders": {"authorization": PRIVATE},
            },
            "usage": {"inputTokens": 3, "outputTokens": 5, "totalTokens": 8, "secret": PRIVATE},
            "principal": PRIVATE,
        }


@pytest.fixture
def configured_provider(monkeypatch):
    monkeypatch.setenv("AIGP_CONSOLE_ASSISTANT_REGION", REGION)
    monkeypatch.setenv("AWS_EC2_METADATA_DISABLED", "true")
    client = ProviderClient()
    construction = []

    def construct(service, **kwargs):
        construction.append((service, kwargs))
        return client

    monkeypatch.setattr(boto3, "client", construct)
    return client, construction


def propose():
    return assistant.propose(
        object(), REQUEST, can_apply=False, required_action=None,
        read_context={"private": PRIVATE},
    )


def observations(caplog):
    records = [
        json.loads(record.getMessage())
        for record in caplog.records
        if record.name == inference_observation.LOGGER.name
    ]
    assert PRIVATE not in caplog.text
    assert NATIVE_ID not in caplog.text
    return records


def assert_terminal(records, result, outcome):
    terminal = [record for record in records if record["event"] == "outcome"]
    assert len(terminal) == 1
    assert terminal[0]["outcome"] == outcome
    assert all(record["request_ref"] == result.proposal_ref for record in records)
    assert all(record["content_capture"] is False for record in records)


def test_real_proposal_response_joins_all_four_events_without_content(configured_provider, caplog):
    client, construction = configured_provider
    result = propose()
    records = observations(caplog)
    assert result.source == "bedrock" and result.summary == PRIVATE
    assert result.applies_automatically is False and result.proposed_configuration == {}
    assert [record["event"] for record in records] == [
        "admitted", "dispatch", "provider-response", "outcome",
    ]
    assert_terminal(records, result, "succeeded")
    provider = records[2]
    assert provider["provider_request_digest"] == "sha256:" + hashlib.sha256(NATIVE_ID.encode()).hexdigest()
    assert [provider[key] for key in ("inputTokens", "outputTokens", "totalTokens")] == [3, 5, 8]
    assert (provider["model_ref"], provider["region"], provider["api"]) == (MODEL, REGION, "Converse")
    assert provider["endpoint"] == "bedrock-runtime.us-west-2.amazonaws.com"
    assert len(client.calls) == len(construction) == 1
    service, setup = construction[0]
    assert service == "bedrock-runtime" and setup["region_name"] == REGION
    assert setup["config"].retries["max_attempts"] == 0
    assert client.calls[0]["inferenceConfig"] == {"maxTokens": 1200}
    payload = json.loads(client.calls[0]["messages"][0]["content"][0]["text"])
    assert payload["request"] == PRIVATE
    assert payload["authorized_context"]["observations"]["private"] == PRIVATE


def test_constructor_failure_closes_admission_once_without_dispatch(
    configured_provider, monkeypatch, caplog,
):
    client, _ = configured_provider
    attempts = []

    def fail(*args, **kwargs):
        attempts.append(args)
        raise RuntimeError(PRIVATE)

    monkeypatch.setattr(boto3, "client", fail)
    result = propose()
    records = observations(caplog)
    assert result.source == "guided" and result.proposed_configuration == {}
    assert len(attempts) == 1 and client.calls == []
    assert [record["event"] for record in records] == ["admitted", "outcome"]
    assert_terminal(records, result, "initialization-failed")
    assert records[-1]["error_category"] == "unclassified"


@pytest.mark.parametrize("code", [None, "ThrottlingException", PRIVATE])
def test_dispatch_failure_is_uncertain_once_and_never_retried(configured_provider, caplog, code):
    client, _ = configured_provider
    client.error = TimeoutError(PRIVATE)
    client.error.response = {"Error": {"Code": code, "Message": PRIVATE}}
    result = propose()
    records = observations(caplog)
    assert result.source == "guided" and len(client.calls) == 1
    assert [record["event"] for record in records] == ["admitted", "dispatch", "outcome"]
    assert_terminal(records, result, "uncertain")
    assert records[-1]["error_category"] == (code if code == "ThrottlingException" else "unclassified")


@pytest.mark.parametrize("text", [
    PRIVATE,
    json.dumps({"summary": PRIVATE, "recommendations": [], "proposed_configuration": {"grant": PRIVATE}}),
    json.dumps({"summary": PRIVATE * 1000, "recommendations": [], "proposed_configuration": {}}),
])
def test_parse_and_safe_patch_failures_keep_one_precise_terminal(configured_provider, caplog, text):
    client, _ = configured_provider
    client.text = text
    result = propose()
    records = observations(caplog)
    assert result.source == "guided" and result.proposed_configuration == {}
    assert PRIVATE not in result.summary and len(client.calls) == 1
    assert [record["event"] for record in records] == [
        "admitted", "dispatch", "provider-response", "outcome",
    ]
    assert_terminal(records, result, "invalid-proposal")


def test_exporter_failure_preserves_single_provider_call_and_returned_proposal(
    configured_provider, monkeypatch,
):
    client, _ = configured_provider
    attempts = []

    def fail(*args, **kwargs):
        attempts.append(args)
        raise RuntimeError(PRIVATE)

    monkeypatch.setattr(inference_observation.LOGGER, "info", fail)
    result = propose()
    assert result.source == "bedrock" and len(client.calls) == 1
    assert len(attempts) == 4
    assert PRIVATE not in json.dumps(attempts)


def test_custom_provider_and_regionless_guidance_do_not_claim_bedrock_events(
    monkeypatch, caplog,
):
    for name in ("AIGP_CONSOLE_ASSISTANT_REGION", "AWS_REGION"):
        monkeypatch.delenv(name, raising=False)

    class CustomProvider:
        def propose(self, *, message, context):
            assert message == PRIVATE
            return assistant.AssistantResponse(
                summary="Private provider guidance", recommendations=(), proposed_configuration={},
            )

    result = assistant.propose(
        object(), REQUEST, can_apply=False, required_action=None, provider=CustomProvider(),
    )
    assert result.summary == "Private provider guidance"
    guided = propose()
    assert guided.source == "guided" and "ValueError: Exact provider region required" in guided.limitation
    assert observations(caplog) == []


def test_route_answers_from_the_profile_model_with_checked_citations_and_no_model_env(configured_provider, monkeypatch):
    # Recorded fake: the assistant@3 answer shape (answer + cited_docs) from the model_profiles.toml primary.
    client, _ = configured_provider
    monkeypatch.delenv("AIGP_CONSOLE_ASSISTANT_MODEL_ID", raising=False)
    client.text = json.dumps({"summary": "From the docs.", "recommendations": [], "proposed_configuration": {},
                              "answer": "Run uv sync.", "cited_docs": ["installation", "not-in-pack"]})
    result = propose()
    assert (result.source, result.model_ref, result.answer) == ("bedrock", MODEL, "Run uv sync.")
    assert result.cited_docs == ("installation",) and result.limitation is None
    assert client.calls[0]["inferenceConfig"] == {"maxTokens": 1200}
    assert "installation" in json.dumps(client.calls[0]["system"])  # the docs pack reached the model


def test_fresh_proposals_keep_distinct_joins(configured_provider, caplog):
    first, second = propose(), propose()
    assert first.proposal_ref != second.proposal_ref
    records = observations(caplog)
    for result in (first, second):
        subset = [record for record in records if record["request_ref"] == result.proposal_ref]
        assert len(subset) == 4
        assert_terminal(subset, result, "succeeded")


def test_http_authorization_precedes_provider_and_response_is_independent_join(
    configured_provider, monkeypatch, caplog,
):
    monkeypatch.setenv("AIGP_CONSOLE_AUTH_MODE", "development")
    monkeypatch.setenv("AIGP_CONSOLE_SOURCE_REVISION", "commit:test")
    state = ConsoleState()
    apply_adoption_bundle(state, adoption_factory())
    headers = {
        "X-AIGP-Subject": "actor:fixture",
        "X-AIGP-Actions": "fleet:read",
        "X-AIGP-Scopes": REQUEST.application_ref,
    }
    client, _ = configured_provider
    with TestClient(create_app(state)) as http:
        denied = http.post(
            "/v1/assistant/proposals", json=REQUEST.model_dump(mode="json"),
            headers={**headers, "X-AIGP-Actions": "build:edit"},
        )
        assert denied.status_code == 403 and client.calls == []
        assert observations(caplog) == []
        response = http.post(
            "/v1/assistant/proposals", json=REQUEST.model_dump(mode="json"), headers=headers,
        )
    assert response.status_code == 200 and len(client.calls) == 1
    records = observations(caplog)
    assert response.json()["source"] == "bedrock"
    assert {record["request_ref"] for record in records} == {response.json()["proposal_ref"]}
    assert sum(record["event"] == "outcome" for record in records) == 1


@pytest.mark.parametrize("usage", [True, -1, 10_000_001, "2", {"secret": PRIVATE}])
def test_observation_drops_noninteger_or_unbounded_units(usage):
    observed = inference_observation.InferenceObservation(
        "assistant-proposal:bf202c13-e043-42b3-a68b-11c0deba42cf", MODEL, REGION,
    )
    result = observed.emit("provider-response", response={"usage": {"inputTokens": usage}})
    assert "inputTokens" not in result
    assert PRIVATE not in json.dumps(result)


def test_observation_keeps_cache_units_as_returned_and_omits_absent_ones():
    observed = inference_observation.InferenceObservation(
        "assistant-proposal:bf202c13-e043-42b3-a68b-11c0deba42cf", MODEL, REGION,
    )
    cached = observed.emit("provider-response", response={"usage": {
        "inputTokens": 3, "outputTokens": 5, "totalTokens": 8,
        "cacheReadInputTokens": 0, "cacheWriteInputTokens": 1024,
    }})
    assert (cached["cacheReadInputTokens"], cached["cacheWriteInputTokens"]) == (0, 1024)
    uncached = observed.emit("provider-response", response={"usage": {"inputTokens": 3}})
    assert "cacheReadInputTokens" not in uncached and "cacheWriteInputTokens" not in uncached


def test_failed_terminal_delivery_is_not_retried_or_reclassified(monkeypatch):
    attempts = []

    def fail(*args, **kwargs):
        attempts.append(args)
        raise RuntimeError(PRIVATE)

    monkeypatch.setattr(inference_observation.LOGGER, "info", fail)
    observed = inference_observation.InferenceObservation(
        "assistant-proposal:bf202c13-e043-42b3-a68b-11c0deba42cf", MODEL, REGION,
    )
    first = observed.emit("outcome", outcome="invalid-proposal")
    assert observed.emit("outcome", outcome="uncertain") == first
    assert first["local_delivery"] == "unavailable" and len(attempts) == 1
