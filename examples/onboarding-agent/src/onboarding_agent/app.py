"""AgentCore Runtime entry point: the signed bundle, the Gateway client (Token Vault bearer) and AgentCore Memory."""

from __future__ import annotations

import os
from pathlib import Path
from typing import Any

from agentic_harness.control_plane.gateway.client import AgenticGatewayClient
from agentic_harness.execution.memory import AgentCoreMemoryStore, ConversationRole, EventPayload, MemoryEvent
from agentic_harness.shared.config import (
    CompiledBindingSubject,
    CompiledBundleExpectation,
    load_compiled_configuration_directory,
)
from agentic_harness.shared.identity.context import IdentityContext, identity_scope
from agentic_harness.shared.identity.delegation.models import JobIdentity
from agentic_harness.shared.identity.delegation.propagation import RUNTIME_JOB_ID_HEADER, RUNTIME_POLICY_SESSION_HEADER
from agentic_harness.shared.identity.integrations.agentcore import token_vault
from opentelemetry import trace

from onboarding_agent.agent import AgentSettings, OnboardingAgent

# shortcut: the bundle and its out-of-band expectation are baked into the digest-pinned image;
# read them from the platform's bundle channel when Execution publishes one for Runtime agents.
BUNDLE_DIR = Path(os.environ.get("AIGP_BUNDLE_DIR", "/app/bundle"))
EXPECTATION = Path(os.environ.get("AIGP_BUNDLE_EXPECTATION", "/app/bundle.expected.json"))
# shortcut: move to agentic_harness ENVELOPE_HEADERS once the SDK pin includes it
RUNTIME_USER_ID_HEADER = "X-Amzn-Bedrock-AgentCore-Runtime-Custom-User-Id"
RUNTIME_CLIENT_ID_HEADER = "X-Amzn-Bedrock-AgentCore-Runtime-Custom-Client-Id"


def load_settings(directory: Path, expectation: Path) -> AgentSettings:
    """Verify the bundle by digest (fail closed) and return the agent settings it carries."""
    expected = CompiledBundleExpectation.model_validate_json(expectation.read_text(encoding="utf-8"))

    def admit(subject: CompiledBindingSubject, plan: dict, secrets: tuple[dict, ...]) -> None:
        if secrets:
            raise ValueError("the onboarding agent declares no secrets")

    return load_compiled_configuration_directory(directory, expected=expected, binding_validator=admit,
                                                 settings_validator=AgentSettings.model_validate).settings


class AgentCoreMemory:
    """Short-term events in the kit's AgentCore Memory (``AIGP_MEMORY_ID``), through the SDK's store."""

    def __init__(self, memory_id: str, client: Any) -> None:
        self._store = AgentCoreMemoryStore(memory_id, client=client)

    def history(self, actor_id: str, session_id: str, limit: int) -> list[tuple[str, str]]:
        if limit == 0:
            return []
        events = self._store.list_events(actor_id, session_id, max_results=limit).events
        turns = [(item.role.value.lower(), item.text) for event in sorted(events, key=lambda event: event.timestamp)
                 for item in event.payload if item.text is not None]
        while turns and turns[0][0] != "user":  # a Converse history starts with a user turn
            turns.pop(0)
        return turns

    def append(self, actor_id: str, session_id: str, role: str, text: str) -> None:
        # skip_extraction=False: send no extractionMode, as before; the kit's Memory decides extraction.
        self._store.create_event(MemoryEvent(actor_id=actor_id, session_id=session_id, skip_extraction=False,
                                             payload=(EventPayload(text=text, role=ConversationRole(role.upper())),)))


def build_agent() -> OnboardingAgent:
    import boto3
    from bedrock_agentcore.runtime import BedrockAgentCoreContext as Context

    settings = load_settings(BUNDLE_DIR, EXPECTATION)
    memory = AgentCoreMemory(os.environ["AIGP_MEMORY_ID"], boto3.client("bedrock-agentcore", settings.region))
    # CUSTOM_JWT Gateway, no SigV4: each call carries the agent's own Token Vault M2M token (this invocation's WAT).
    signer = token_vault.TokenVaultGatewaySigner.from_environ(os.environ, Context.get_workload_access_token)
    return OnboardingAgent(settings, AgenticGatewayClient(settings.gateway_url, settings.region, signer=signer),
                           memory, stage=os.environ["AIGP_RESOURCE_PREFIX"])


def handle(agent: OnboardingAgent, payload: dict[str, Any], *, session_id: str | None,
           request_id: str | None, headers: dict[str, str] | None = None) -> dict[str, Any]:
    """The conversation ID (S) comes from the allowlisted headers or the Runtime session, never the payload (R7).

    User and client are set by the Gateway interceptor from the verified token; the job is optional."""
    found = {key.lower(): value for key, value in (headers or {}).items() if value}
    session_id = found.get(RUNTIME_POLICY_SESSION_HEADER.lower()) or session_id
    user, client = found.get(RUNTIME_USER_ID_HEADER.lower()), found.get(RUNTIME_CLIENT_ID_HEADER.lower())
    job = found.get(RUNTIME_JOB_ID_HEADER.lower())
    prompt, fault = payload.get("prompt"), payload.get("fault")
    if not session_id or not request_id or not isinstance(prompt, str) or not prompt.strip():
        return {"error": "a Runtime session, a request ID and a non-empty prompt are required"}
    if fault not in (None, "primary_server_error"):
        return {"error": "the only fault is primary_server_error"}
    attributes = {"session.id": session_id, "enduser.id": user, "aigp.client.id": client, "aigp.job.id": job}
    trace.get_current_span().set_attributes({key: value for key, value in attributes.items() if value})
    try:
        identity = IdentityContext().with_job(JobIdentity(job_id=job or session_id, policy_session_id=session_id))
    except ValueError:
        return {"error": "the session ID must be 1 to 128 letters, digits or hyphens"}
    with identity_scope(identity):  # the SDK's Gateway clients send S as the policy session on every call
        return agent.ask(prompt, actor_id=user or client or session_id, session_id=session_id,
                         request_id=request_id, fail_primary=fault is not None)


def main() -> None:
    from bedrock_agentcore.runtime import BedrockAgentCoreApp, BedrockAgentCoreContext

    app = BedrockAgentCoreApp()
    agent = build_agent()
    app.entrypoint(lambda payload, context: handle(agent, payload, session_id=context.session_id,
                   headers=context.request_headers, request_id=BedrockAgentCoreContext.get_request_id()))
    app.run()


if __name__ == "__main__":
    main()
