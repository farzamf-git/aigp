"""The agent on the real SDK ``AgenticGatewayClient`` with a recording transport: no network."""

import json

from agentic_harness.control_plane.gateway.client import AgenticGatewayClient
from agentic_harness.control_plane.gateway.testing import RecordingTransport, StaticSigner, json_response

from onboarding_agent.agent import OnboardingAgent
from tests.fakes import DRILL, MODEL, SETTINGS, STAGE, FakeMemory, with_drill

DOCS = {"results": [{"doc_id": "installation", "text": "Use Python 3.12 or newer."}]}
REPLY = {"answer": "3.12 or newer.", "citations": ["installation"], "fact": "3.12"}


class EchoTransport(RecordingTransport):
    """Answers each MCP request with its own JSON-RPC ID, as the Gateway does."""

    def post(self, **kwargs):
        response = super().post(**kwargs)
        request = json.loads(kwargs["body"])
        if "jsonrpc" in request:
            payload = json.loads(response.text)
            return json_response(json.dumps({**payload, "id": request["id"]}))
        return response


def test_tool_and_model_calls_use_only_gateway_routes():
    mcp = {"jsonrpc": "2.0", "id": 0,
           "result": {"content": [{"type": "text", "text": json.dumps(DOCS)}], "isError": False}}
    message = {"id": "msg_1", "type": "message", "role": "assistant", "model": "us.anthropic.claude-haiku-5-5",
               "content": [{"type": "text", "text": json.dumps(REPLY)}], "stop_reason": "end_turn",
               "usage": {"input_tokens": 10, "output_tokens": 5}}
    transport = EchoTransport([json_response(json.dumps(mcp)), json_response(json.dumps(message))])
    client = AgenticGatewayClient(SETTINGS.gateway_url, SETTINGS.region, signer=StaticSigner(), transport=transport)
    reply = OnboardingAgent(SETTINGS, client, FakeMemory(), stage=STAGE).ask(
        "Which Python?", actor_id="a", session_id="s", request_id="r1")
    assert reply["fact"] == "3.12" and reply["citations"] == ["installation"]
    urls = [item["url"] for item in transport.requests]
    host = SETTINGS.gateway_url.removesuffix("/mcp")
    # The Bedrock InvokeModel path the kit's model targets declare (kit/aigp/use-case-dedicated-services.yaml).
    assert urls == [SETTINGS.gateway_url, f"{host}/inference/model/{MODEL}/invoke"]  # the stage alias
    assert "model" not in json.loads(transport.requests[1]["body"])
    tool_call = json.loads(transport.requests[0]["body"])
    assert tool_call["params"]["name"] == SETTINGS.search_tool


def test_the_forced_failure_requests_the_drill_alias_on_the_same_invoke_path():
    mcp = {"jsonrpc": "2.0", "id": 0,
           "result": {"content": [{"type": "text", "text": json.dumps(DOCS)}], "isError": False}}
    message = {"id": "msg_1", "type": "message", "role": "assistant", "model": "served-by-the-fallback",
               "content": [{"type": "text", "text": json.dumps(REPLY)}], "stop_reason": "end_turn",
               "usage": {"input_tokens": 10, "output_tokens": 5}}
    transport = EchoTransport([json_response(json.dumps(mcp)), json_response(json.dumps(message))])
    client = AgenticGatewayClient(SETTINGS.gateway_url, SETTINGS.region, signer=StaticSigner(), transport=transport)
    reply = OnboardingAgent(with_drill(), client, FakeMemory(), stage=STAGE).ask(
        "Which Python?", actor_id="a", session_id="s", request_id="r1", fail_primary=True)
    assert reply["fact"] == "3.12"
    host = SETTINGS.gateway_url.removesuffix("/mcp")
    # The Gateway's drill rule matches this model and pins the primary target to a model it cannot serve.
    assert transport.requests[1]["url"] == f"{host}/inference/model/{DRILL}/invoke"


class Vault:
    """The Token Vault data plane: records each GetResourceOauth2Token and answers one M2M access token."""

    def __init__(self):
        self.calls = []

    def get_resource_oauth2_token(self, **kwargs):
        self.calls.append(kwargs)
        return {"accessToken": "agent-m2m-token"}


def test_both_gateway_hops_carry_the_token_vault_bearer_minted_with_the_invocation_wat():
    """Runtime -> Gateway on a CUSTOM_JWT Gateway: no SigV4; each call is a Bearer from the Token Vault (M2M)."""
    from agentic_harness.shared.identity.integrations.agentcore.token_vault import Oauth2CredentialProviderManager

    from onboarding_agent.app import token_vault

    vault = Vault()
    manager = Oauth2CredentialProviderManager(control_client=object(), data_client=vault)
    environ = {"AIGP_GATEWAY_CREDENTIAL_PROVIDER": "example-agent-gateway",
               "AIGP_GATEWAY_SCOPE": "example-gateway/invoke"}
    signer = token_vault.TokenVaultGatewaySigner.from_environ(environ, lambda: "wat-of-this-invocation",
                                                              manager=manager)
    mcp = {"jsonrpc": "2.0", "id": 0,
           "result": {"content": [{"type": "text", "text": json.dumps(DOCS)}], "isError": False}}
    message = {"id": "msg_1", "type": "message", "role": "assistant", "model": "us.anthropic.claude-haiku-5-5",
               "content": [{"type": "text", "text": json.dumps(REPLY)}], "stop_reason": "end_turn",
               "usage": {"input_tokens": 10, "output_tokens": 5}}
    transport = EchoTransport([json_response(json.dumps(mcp)), json_response(json.dumps(message))])
    client = AgenticGatewayClient(SETTINGS.gateway_url, SETTINGS.region, signer=signer, transport=transport)
    reply = OnboardingAgent(SETTINGS, client, FakeMemory(), stage=STAGE).ask(
        "Which Python?", actor_id="a", session_id="s", request_id="r1")
    assert reply["fact"] == "3.12"
    assert [item["headers"]["Authorization"] for item in transport.requests] == ["Bearer agent-m2m-token"] * 2
    assert all("X-Amz-Date" not in item["headers"] for item in transport.requests)
    assert vault.calls == [{"workloadIdentityToken": "wat-of-this-invocation",
                            "resourceCredentialProviderName": "example-agent-gateway",
                            "scopes": ["example-gateway/invoke"], "oauth2Flow": "M2M"}] * 2


def test_the_conversation_id_in_the_runtime_headers_is_the_policy_session_on_the_tool_call():
    """S in (the allowlisted Runtime header), S out (the policy session header the Gateway's policy engine reads)."""
    from onboarding_agent.app import handle

    mcp = {"jsonrpc": "2.0", "id": 0,
           "result": {"content": [{"type": "text", "text": json.dumps(DOCS)}], "isError": False}}
    message = {"id": "msg_1", "type": "message", "role": "assistant", "model": "us.anthropic.claude-haiku-5-5",
               "content": [{"type": "text", "text": json.dumps(REPLY)}], "stop_reason": "end_turn",
               "usage": {"input_tokens": 10, "output_tokens": 5}}
    transport = EchoTransport([json_response(json.dumps(mcp)), json_response(json.dumps(message))])
    client = AgenticGatewayClient(SETTINGS.gateway_url, SETTINGS.region, signer=StaticSigner(), transport=transport)
    memory = FakeMemory()
    conversation = "0b5c2f8e-6d1a-4c39-9f6e-2a7d1e4b8c90"
    headers = {"x-amzn-bedrock-agentcore-runtime-custom-policy-session-id": conversation,
               "X-Amzn-Bedrock-AgentCore-Runtime-Custom-User-Id": "user-pseudonym"}
    reply = handle(OnboardingAgent(SETTINGS, client, memory, stage=STAGE), {"prompt": "Which Python?"},
                   session_id="runtime-session", request_id="r1", headers=headers)
    assert reply["fact"] == "3.12"
    tool_headers = {key.lower(): value for key, value in transport.requests[0]["headers"].items()}
    assert tool_headers["x-amzn-bedrock-agentcore-policy-session-id"] == conversation
    assert set(memory.events) == {("user-pseudonym", conversation)}  # the Memory actor is the user, keyed by S
