"""One question, one retrieval call and one model call, both through the AIGP Gateway (plan 5.6).

The agent holds no fallback, Guardrail, budget or routing logic: the platform owns them (R4, R5, R8). The model
call names only its stage's alias of the primary route (the bundle's ``stage_models``, picked by the Runtime's
resource prefix); that stage's GatewayRule alone matches it, pins the real model and applies the catalog fallback,
so nothing retries twice. A Gateway refusal is returned unchanged with the request ID; it is never retried here.
``fail_primary`` (acceptance E5) requests the stage's drill alias instead: the Gateway's primary attempt fails and
its fallback serves. Without a drill alias (production) it is a ``FaultInjectionRefused`` refusal.
"""

from __future__ import annotations

import logging
from typing import Any, Protocol

from agentic_harness.control_plane.gateway.errors import GatewayError
from agentic_harness.shared.config import ConfigModel
from agentic_harness.shared.contracts import ImmutableSchema
from pydantic import Field, ValidationError

PROMPT_VERSION = "onboarding-answer-v2"
SYSTEM_PROMPT = (
    "You help a new team onboard to AIGP. Answer only from the documents given in the user turn. "
    'Reply with one JSON object and nothing else: {"answer": str, "citations": [doc_id, ...], '
    '"fact": str | null}. "citations" lists the doc_id of every document you used, at least one. '
    '"fact" is the single short value that answers the question (a name, number, ID or file path), or null. '
    "Give it bare: no markdown, link syntax or leading @ on a handle. When asked which file or setting "
    "controls something, give the file or setting that holds the value, not a command that changes it. "
    "If the documents do not answer the question, say so in answer, cite nothing and set fact to null."
)
LOGGER = logging.getLogger(__name__)
_ALIAS = r"^[a-zA-Z0-9][a-zA-Z0-9._:-]*$"


class StageModels(ConfigModel):
    """One stage's model aliases (the hub catalog's model_alias_pattern); its GatewayRules alone match them."""

    model: str = Field(pattern=_ALIAS, max_length=256)  # the primary route's alias; the Gateway applies the fallback
    drill: str | None = Field(pattern=_ALIAS, max_length=256)  # only under a profile that allows a forced failure


class ModelRequest(ConfigModel):
    """Control's model request maxima (the hub's model_request, copied into this bundle). The Gateway refuses any
    call past them, so the agent shapes every call to fit; it holds none of these numbers itself."""

    system_chars: int = Field(ge=1)
    history_turns: int = Field(ge=0)
    history_turn_chars: int = Field(ge=1)
    documents: int = Field(ge=1, le=10)  # search_docs top_k is 1 to 10
    document_chars: int = Field(ge=1)
    request_turn_chars: int = Field(ge=1)
    max_tokens: int = Field(ge=1)
    temperature_max: float = Field(ge=0.0, le=1.0)


TEMPERATURE = 0.0  # deterministic answers; Control bounds temperature from above (it does not change the price)


class AgentSettings(ConfigModel):
    """The agent's part of the signed Control bundle; nothing has a default the bundle should own."""

    stage_models: dict[str, StageModels] = Field(min_length=1)  # by stage ResourcePrefix (one bundle, every stage)
    gateway_url: str = Field(pattern=r"^https://\S+$")
    region: str = Field(pattern=r"^us-[a-z]+-[0-9]$")
    search_tool: str = Field(min_length=1, max_length=256)  # the exact Gateway tool name
    model_request: ModelRequest  # Control's maxima for every model call


class FaultInjectionRefused(GatewayError):
    """A forced primary failure, but the bundle carries no fallback drill alias (production hardening profile)."""


class Gateway(Protocol):
    """The two ``AgenticGatewayClient`` methods the agent uses."""

    def converse(self, kwargs: dict[str, Any], **options: Any) -> dict[str, Any]: ...

    def call_tool(self, tool_name: str, arguments: dict[str, Any], **options: Any) -> dict[str, Any]: ...


class Memory(Protocol):
    """Short-term memory per user and session (AgentCore Memory events)."""

    def history(self, actor_id: str, session_id: str, limit: int) -> list[tuple[str, str]]: ...

    def append(self, actor_id: str, session_id: str, role: str, text: str) -> None: ...


class Document(ImmutableSchema):
    doc_id: str = Field(min_length=1, max_length=256)
    text: str  # cut to Control's document_chars before it goes into a model call


class Answer(ImmutableSchema):
    answer: str = Field(max_length=8_000)
    citations: tuple[str, ...] = Field(default=(), max_length=10)
    fact: str | None = Field(default=None, max_length=512)


class AnswerRejected(ValueError):
    """The model output is not the declared JSON or cites a document it was not given."""


def parse_documents(result: dict[str, Any]) -> tuple[Document, ...]:
    """Read the ``search_docs`` payload the Gateway client returns; a malformed body fails closed."""
    results = result.get("results") if isinstance(result, dict) else None
    if not isinstance(results, list):
        raise GatewayError("search_docs returned an unexpected payload shape")
    return tuple(Document.model_validate(item) for item in results)


def parse_answer(response: dict[str, Any], documents: tuple[Document, ...]) -> Answer:
    blocks = response.get("output", {}).get("message", {}).get("content") or ()
    text = "".join(block.get("text", "") for block in blocks).strip()
    try:
        answer = Answer.model_validate_json(text)
    except ValidationError as exc:
        raise AnswerRejected("the model reply is not the declared JSON object") from exc
    unknown = set(answer.citations) - {item.doc_id for item in documents}
    if unknown:
        raise AnswerRejected(f"the reply cites documents it was not given: {sorted(unknown)}")
    return answer


def _user_turn(question: str, documents: tuple[Document, ...]) -> str:
    sources = "\n\n".join(f"<doc id={item.doc_id!r}>\n{item.text}\n</doc>" for item in documents)
    return f"Documents:\n{sources}\n\nQuestion: {question}"


class RequestTooLarge(GatewayError):
    """The question with its documents is longer than Control's request_turn_chars; nothing is sent."""


class OnboardingAgent:
    def __init__(self, settings: AgentSettings, gateway: Gateway, memory: Memory, *, stage: str) -> None:
        if stage not in settings.stage_models:  # fail closed: never another stage's alias
            raise ValueError(f"the bundle has no model aliases for stage {stage!r}")
        limits = settings.model_request
        if len(SYSTEM_PROMPT) > limits.system_chars or TEMPERATURE > limits.temperature_max:
            raise ValueError("the system prompt or temperature is past the bundle's model_request limits")
        self._models = settings.stage_models[stage]
        self._settings = settings
        self._gateway, self._memory = gateway, memory

    def ask(self, question: str, *, actor_id: str, session_id: str, request_id: str,
            fail_primary: bool = False) -> dict[str, Any]:
        """Answer one question; return the answer, or the platform refusal unchanged."""
        settings = self._settings
        try:
            model = self._models.model
            if fail_primary:
                if self._models.drill is None:
                    raise FaultInjectionRefused("a forced primary failure is refused: the bundle has no fallback "
                                                "drill (production hardening profile)")
                model = self._models.drill
                LOGGER.warning("forced primary failure (fallback drill)",
                               extra={"application_job_id": request_id, "model": model})
            limits = settings.model_request
            found = parse_documents(self._gateway.call_tool(
                settings.search_tool, {"query": question, "top_k": limits.documents}, application_job_id=request_id))
            documents = tuple(item.model_copy(update={"text": item.text[:limits.document_chars]})
                              for item in found[:limits.documents])
            turn = _user_turn(question, documents)
            if len(turn) > limits.request_turn_chars:
                raise RequestTooLarge(f"the question and its documents are {len(turn)} characters; the bundle "
                                      f"allows {limits.request_turn_chars}")
            cut = limits.history_turn_chars
            messages = [{"role": role, "content": [{"text": text[:cut]}]}  # at most history_turns turns
                        for role, text in self._memory.history(actor_id, session_id, limits.history_turns)]
            messages.append({"role": "user", "content": [{"text": turn}]})
            response = self._gateway.converse({
                "modelId": model, "system": [{"text": SYSTEM_PROMPT}], "messages": messages,
                # No temperature: the current Claude models on Bedrock refuse it ("temperature is deprecated
                # for this model", np 2026-11-13); TEMPERATURE stays checked against Control's maximum.
                "inferenceConfig": {"maxTokens": limits.max_tokens},
                # T-obs-3: the conversation view joins invocation logs to the span's session.id by this key.
                "requestMetadata": {"aigp_session": session_id}}, application_job_id=request_id)
        except GatewayError as refusal:
            return {"refusal": str(refusal), "error_type": type(refusal).__name__, "request_id": request_id}
        answer = parse_answer(response, documents)
        self._memory.append(actor_id, session_id, "user", question)
        self._memory.append(actor_id, session_id, "assistant", answer.answer)
        return {**answer.model_dump(mode="json"), "request_id": request_id, "prompt_version": PROMPT_VERSION}
