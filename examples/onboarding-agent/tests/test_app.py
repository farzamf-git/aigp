"""Runtime wiring: the signed bundle (fail closed), AgentCore Memory events and the session rule (R7)."""

import hashlib
import json
from datetime import datetime

import pytest
from agentic_harness.shared.config import CompiledBindingSubject, CompiledBundleExpectation
from agentic_harness.shared.config.canonical import canonical_bytes

from onboarding_agent.agent import OnboardingAgent
from onboarding_agent.app import AgentCoreMemory, handle, load_settings
from tests.fakes import SETTINGS, STAGE, FakeGateway, FakeMemory, model_reply, tool_result


def _sha(data):
    return "sha256:" + hashlib.sha256(data).hexdigest()


def _bundle(tmp_path, settings, secrets=()):
    subject = CompiledBindingSubject(
        application_ref="application:onboarding-agent", environment="environment:dev", scope_ref="scope:demo",
        target_binding_ref="target:runtime", source_subject_ref="source:onboarding-agent@commit",
        sdk_release_ref="sdk:d50a2a0e", adopter_ref="adopter:build", compiler_revision="aigp-compiler-v1",
        compilation_ref="compilation:1",
    )
    configuration = canonical_bytes({
        "schema_version": "aigp.compiled-configuration.v1", **subject.model_dump(), "settings": settings,
        "runtime_binding_plan": {"binding_ref": "binding:approved"}, "secret_policies": list(secrets),
    })
    files = {"effective-configuration.json": configuration}
    manifest = canonical_bytes({
        "schema_version": "aigp.generated-bundle.v1", "canonicalization_revision": "aigp-json-v1",
        "generator_version": "aigp-wiring-v1", "subject": subject, "wiring_template_ref": "template:approved",
        "files": [{"filename": n, "size_bytes": len(d), "digest": _sha(d)} for n, d in files.items()],
    })
    files["bundle.manifest.json"] = manifest
    bundle = tmp_path / "bundle"
    bundle.mkdir()
    for name, data in files.items():
        (bundle / name).write_bytes(data)
    expected = tmp_path / "expected.json"
    expected.write_text(CompiledBundleExpectation(
        bundle_digest=_sha(manifest), subject=subject, generator_version="aigp-wiring-v1",
        wiring_template_ref="template:approved").model_dump_json())
    return bundle, expected


def test_settings_come_from_the_verified_bundle_only(tmp_path):
    bundle, expected = _bundle(tmp_path, SETTINGS.model_dump(mode="json"))
    assert load_settings(bundle, expected) == SETTINGS


def test_a_tampered_bundle_or_a_declared_secret_is_refused(tmp_path):
    bundle, expected = _bundle(tmp_path, SETTINGS.model_dump(mode="json"))
    (bundle / "effective-configuration.json").write_bytes(b"{}")
    with pytest.raises(ValueError):
        load_settings(bundle, expected)
    other = tmp_path / "other"
    other.mkdir()
    bundle, expected = _bundle(other, SETTINGS.model_dump(mode="json"), secrets=[{"ref": "secret:x"}])
    with pytest.raises(ValueError, match="no secrets"):
        load_settings(bundle, expected)


class FakeMemoryClient:
    def __init__(self):
        self.created = []

    def create_event(self, **kwargs):
        self.created.append(kwargs)
        return {"event": {"eventId": "e-1"}}

    def list_events(self, **kwargs):
        assert kwargs["includePayloads"] is True and kwargs["maxResults"] == 4
        return {"events": [
            {"actorId": "actor", "sessionId": "sess", "eventTimestamp": datetime(2026, 11, 5, 10, 2),
             "payload": [{"conversational": {"role": "ASSISTANT", "content": {"text": "a1"}}}]},
            {"actorId": "actor", "sessionId": "sess", "eventTimestamp": datetime(2026, 11, 5, 10, 1),
             "payload": [{"conversational": {"role": "USER", "content": {"text": "q1"}}}]},
            {"actorId": "actor", "sessionId": "sess", "eventTimestamp": datetime(2026, 11, 5, 10, 0),
             "payload": [{"conversational": {"role": "ASSISTANT", "content": {"text": "orphan"}}}]},
        ]}


def test_memory_reads_events_in_order_from_a_user_turn_and_writes_conversational_events():
    client = FakeMemoryClient()
    memory = AgentCoreMemory("mem-1", client)
    assert memory.history("actor", "sess", 4) == [("user", "q1"), ("assistant", "a1")]
    memory.append("actor", "sess", "user", "q2")
    (event,) = client.created
    assert (event["memoryId"], event["actorId"], event["sessionId"]) == ("mem-1", "actor", "sess")
    assert event["payload"] == [{"conversational": {"content": {"text": "q2"}, "role": "USER"}}]
    assert set(event) == {"memoryId", "actorId", "sessionId", "eventTimestamp", "payload"}  # no extractionMode


class RecordingAgent:
    def __init__(self):
        self.calls = []

    def ask(self, question, **kwargs):
        self.calls.append((question, kwargs))
        return {"ok": True}


def test_the_session_comes_from_the_runtime_never_from_the_payload():
    agent = RecordingAgent()
    handle(agent, {"prompt": "q", "session_id": "forged"}, session_id="runtime-s", request_id="req")
    assert agent.calls == [("q", {"actor_id": "runtime-s", "session_id": "runtime-s", "request_id": "req",
                                  "fail_primary": False})]
    assert "error" in handle(agent, {"prompt": "q"}, session_id=None, request_id="req")
    assert "error" in handle(agent, {"prompt": " "}, session_id="s", request_id="req")
    assert "error" in handle(agent, {"prompt": "q", "fault": "anything"}, session_id="s", request_id="req")
    handle(agent, {"prompt": "q", "fault": "primary_server_error"}, session_id="s", request_id="req")
    assert len(agent.calls) == 2 and agent.calls[1][1]["fail_primary"] is True


def test_the_model_call_carries_the_span_session_as_aigp_session_for_the_conversation_join():
    docs = [{"doc_id": "installation", "text": "Use Python 3.12."}]
    reply = json.dumps({"answer": "3.12.", "citations": ["installation"], "fact": "3.12"})
    gateway = FakeGateway([tool_result(docs)], [model_reply(reply)])
    agent = OnboardingAgent(SETTINGS, gateway, FakeMemory(), stage=STAGE)
    handle(agent, {"prompt": "q", "session_id": "forged"}, session_id="runtime-s", request_id="req")
    (kwargs,) = [call[1] for call in gateway.calls if call[0] == "model"]
    assert kwargs["requestMetadata"] == {"aigp_session": "runtime-s"}  # the same value app.py puts on session.id
