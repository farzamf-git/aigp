"""Hermetic fakes: a Gateway that replays recorded results and an in-memory short-term memory."""

from __future__ import annotations

from typing import Any

from onboarding_agent.agent import AgentSettings

STAGE = "probe"  # the Runtime's AIGP_RESOURCE_PREFIX
MODEL = "probe-dev-primary.us.anthropic.claude-haiku-5-5"
DRILL = "probe-dev-drill.us.anthropic.claude-haiku-5-5"
SETTINGS = AgentSettings(
    # What probe_kit.py use-case-bundle writes (hub model_alias_pattern); dev only here, production: no drill.
    stage_models={STAGE: {"model": MODEL, "drill": None}},
    gateway_url="https://aigp-np-gw.gateway.bedrock-agentcore.us-west-2.amazonaws.com/mcp",
    region="us-west-2",
    search_tool="onboarding-search-docs___search_docs",
    # Control's maxima (agentic-harness hub model_request) as probe_kit.py use-case-bundle copies them.
    model_request={"system_chars": 1024, "history_turns": 6, "history_turn_chars": 8000, "documents": 4,
                   "document_chars": 20000, "request_turn_chars": 90000, "max_tokens": 600, "temperature_max": 1.0},
)


def tool_result(results: list[dict[str, str]]) -> dict[str, Any]:
    return {"results": results}  # the client returns the tool's parsed JSON payload


def model_reply(text: str) -> dict[str, Any]:
    return {"output": {"message": {"role": "assistant", "content": [{"text": text}]}}, "stopReason": "end_turn"}


class FakeGateway:
    def __init__(self, tools: list[Any], models: list[Any]) -> None:
        self.tools, self.models, self.calls = list(tools), list(models), []

    def _next(self, queue: list[Any]) -> Any:
        item = queue.pop(0)
        if isinstance(item, Exception):
            raise item
        return item

    def call_tool(self, tool_name: str, arguments: dict[str, Any], **options: Any) -> dict[str, Any]:
        self.calls.append(("tool", tool_name, arguments, options))
        return self._next(self.tools)

    def converse(self, kwargs: dict[str, Any], **options: Any) -> dict[str, Any]:
        self.calls.append(("model", kwargs, options))
        return self._next(self.models)


class FakeMemory:
    def __init__(self) -> None:
        self.events: dict[tuple[str, str], list[tuple[str, str]]] = {}

    def history(self, actor_id: str, session_id: str, limit: int) -> list[tuple[str, str]]:
        return self.events.get((actor_id, session_id), [])[-limit:] if limit else []

    def append(self, actor_id: str, session_id: str, role: str, text: str) -> None:
        self.events.setdefault((actor_id, session_id), []).append((role, text))


def with_drill(settings: AgentSettings = SETTINGS) -> AgentSettings:
    """The np profile: the stage also has its drill alias."""
    stage_models = {STAGE: {"model": MODEL, "drill": DRILL}}
    return AgentSettings.model_validate({**settings.model_dump(), "stage_models": stage_models})
