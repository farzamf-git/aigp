"""The Gateway inference target path in every template is one AgentCore accepts, and the SDK calls it.

Hook-up attempt 4 (np, 2026-11-10) failed at CreateGatewayTarget: ``Invalid inference operation path
'/converse'``. INFERENCE_TARGET_PATHS is the supported list from the AgentCore Gateway docs.
"""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

import pytest
import yaml

from agentic_harness.control_plane.gateway.client import AgenticGatewayClient
from agentic_harness.control_plane.gateway.errors import GatewayProtocolError
from agentic_harness.control_plane.gateway.targets.inference.client import INFERENCE_TARGET_PATHS
from agentic_harness.control_plane.gateway.testing import (
    RecordingTransport,
    StaticSigner,
    json_response,
)

ROOT = Path(__file__).resolve().parents[3]
TEMPLATE_DIRS = (ROOT / "apps/console/infra/templates", ROOT / "tests/fixtures")
KIT_TEMPLATE = ROOT / "apps/console/infra/templates/use-case-dedicated-services.yaml"
GATEWAY = "https://aigp-np-gw-abc123.gateway.bedrock-agentcore.us-west-2.amazonaws.com/mcp"
PROFILE = "arn:aws:bedrock:us-west-2:123456789012:inference-profile/us.anthropic.claude-haiku-5-5"


class _Loader(yaml.SafeLoader):
    """Reads CloudFormation short-form tags as plain values; only the paths matter here."""


_Loader.add_multi_constructor("!", lambda loader, suffix, node: None)


def _inference_paths(template: Any) -> list[str]:
    resources = template.get("Resources") if isinstance(template, dict) else None
    paths = []
    for body in (resources or {}).values():
        if isinstance(body, dict) and body.get("Type") == "AWS::BedrockAgentCore::GatewayTarget":
            provider = (body["Properties"]["TargetConfiguration"].get("Inference") or {}).get("Provider") or {}
            paths += [operation["Path"] for operation in provider.get("Operations", [])]
    return paths


def _templates() -> dict[Path, Any]:
    found = {}
    for directory in TEMPLATE_DIRS:
        for path in sorted(directory.rglob("*.yaml")):
            found[path] = yaml.load(path.read_text(encoding="utf-8"), Loader=_Loader)  # noqa: S506 - SafeLoader subclass
    return found


def test_every_inference_target_path_is_one_agentcore_accepts():
    paths = {path: _inference_paths(template) for path, template in _templates().items()}
    assert paths[KIT_TEMPLATE] == ["/model/{model}/invoke", "/model/{model}/invoke"]
    for path, operations in paths.items():
        assert set(operations) <= set(INFERENCE_TARGET_PATHS), path


def test_the_sdk_calls_claude_on_the_path_the_kit_template_declares():
    message = {"type": "message", "role": "assistant", "content": [{"type": "text", "text": "hi"}],
               "stop_reason": "end_turn", "usage": {"input_tokens": 3, "output_tokens": 1}}
    transport = RecordingTransport([json_response(json.dumps(message))])
    client = AgenticGatewayClient(GATEWAY, "us-west-2", signer=StaticSigner(), transport=transport)
    reply = client.converse({"modelId": PROFILE, "messages": [{"role": "user", "content": [{"text": "hello"}]}],
                             "inferenceConfig": {"maxTokens": 64}})
    assert reply["output"]["message"]["content"] == [{"text": "hi"}]
    (request,) = transport.requests
    # The profile ID, not the ARN: the model the target lists (PrimaryModelId) and InvokeModel accepts.
    assert request["url"] == GATEWAY.removesuffix("/mcp") + "/inference/model/us.anthropic.claude-haiku-5-5/invoke"
    body = json.loads(request["body"])
    assert body["anthropic_version"] == "bedrock-2023-05-31" and "model" not in body and body["max_tokens"] == 64
    assert "anthropic-version" not in {key.lower() for key in request["headers"]}
    assert "/model/{model}/invoke" in _inference_paths(yaml.load(KIT_TEMPLATE.read_text(encoding="utf-8"),
                                                                  Loader=_Loader))  # noqa: S506


def test_request_metadata_rides_the_invokemodel_header_and_no_route_drops_it():
    """T-obs-3: the kit's requestMetadata reaches InvokeModel as X-Amzn-Bedrock-Request-Metadata (the invocation log's
    requestMetadata); a route with no documented carrier refuses it instead of dropping it."""
    message = {"type": "message", "role": "assistant", "content": [{"type": "text", "text": "hi"}],
               "stop_reason": "end_turn", "usage": {"input_tokens": 3, "output_tokens": 1}}
    transport = RecordingTransport([json_response(json.dumps(message))])
    client = AgenticGatewayClient(GATEWAY, "us-west-2", signer=StaticSigner(), transport=transport)
    call = {"messages": [{"role": "user", "content": [{"text": "hello"}]}], "inferenceConfig": {"maxTokens": 64},
            "requestMetadata": {"aigp_session": "s-1"}}
    client.converse({"modelId": PROFILE, **call})
    (request,) = transport.requests
    assert json.loads(request["headers"]["X-Amzn-Bedrock-Request-Metadata"]) == {"aigp_session": "s-1"}
    assert "requestMetadata" not in json.loads(request["body"])
    with pytest.raises(GatewayProtocolError, match="requestMetadata has no carrier on the chat_completions route"):
        client.converse({"modelId": "mistral.mistral-large", **call})
    assert len(transport.requests) == 1
