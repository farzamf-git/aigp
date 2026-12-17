"""Native Bedrock Guardrail binding for Converse and selective content.

The model-aware ceiling AWS applies to the Converse request + completion: denied
topics, prompt-attack detection, PII detection/masking. This plane is a thin,
import-safe helper the LLM seam uses to:

- build the Converse ``guardrailConfig`` block from an explicit guardrail id +
  version (:func:`guardrail_config`), and
- detect a guardrail **intervention** on a response (:func:`intervened`) so the
  seam can surface it as a first-class outcome (route to human review) rather
  than silently passing masked/blocked text on.

Applied on the DIRECT Bedrock path only: a gateway inference route that
translates to OpenAI chat-completions cannot carry a Converse
``guardrailConfig`` (the guardrail is configured server-side on the connector
there). No AWS/model import at module load; everything reads plain values +
dicts, so the caller owns where the id/version come from (config, discovery,...).
"""

from __future__ import annotations

from enum import StrEnum
from typing import Any

from agentic_harness.governance.guardrails.integrations.evidence import GuardrailEvidence
from agentic_harness.shared.contracts import SafeReference


class GuardContentQualifier(StrEnum):
    """Bedrock qualifiers for selective guardrail evaluation."""

    GROUNDING_SOURCE = "grounding_source"
    QUERY = "query"
    GUARD_CONTENT = "guard_content"


class GuardrailIntervention(Exception):
    """Raised when a Bedrock Guardrail blocks/masks a model call.

    Carries the guardrail ``stopReason`` and any trace assessment so the caller
    can log the reason and route the affected phase to human review (HITL).
    """

    def __init__(self, stop_reason: str, assessment: Any = None) -> None:
        self.stop_reason = stop_reason
        self.assessment = assessment
        super().__init__(f"bedrock guardrail intervened (stopReason={stop_reason!r})")


def guardrail_config(
    guardrail_id: str | None,
    version: str | None = None,
    *,
    enabled: bool = True,
    trace: bool = False,
) -> dict | None:
    """Build the Converse ``guardrailConfig`` block, or ``None`` when disabled.

    Returns ``None`` only when explicitly disabled. Enabled-without-id is a
    configuration error so model traffic cannot silently bypass the guardrail.
    When ``trace`` is set, includes ``trace`` so an intervention's reason is
    observable.
    """
    if not enabled:
        return None
    if not guardrail_id:
        raise ValueError("enabled guardrail requires guardrail_id")
    if not version:
        raise ValueError("enabled guardrail requires guardrail_version")
    return {
        "guardrailIdentifier": guardrail_id,
        "guardrailVersion": version,
        "trace": "enabled" if trace else "disabled",
    }


def guard_content(
    text: str,
    *,
    qualifiers: tuple[GuardContentQualifier | str, ...] = (GuardContentQualifier.GUARD_CONTENT,),
) -> dict[str, Any]:
    """Build a Converse ``guardContent`` block for untrusted content.

    Use ``GROUNDING_SOURCE`` for retrieved/tool evidence and ``QUERY`` for the
    user's question when contextual-grounding checks are enabled. The host owns
    trust classification and must wrap every untrusted source consistently.
    """

    resolved = [q.value if isinstance(q, GuardContentQualifier) else q for q in qualifiers]
    allowed = {item.value for item in GuardContentQualifier}
    invalid = sorted(set(resolved) - allowed)
    if invalid:
        raise ValueError(f"unsupported guardContent qualifiers: {invalid}")
    if not text:
        raise ValueError("guardContent text must not be empty")
    return {"guardContent": {"text": {"text": text, "qualifiers": resolved}}}


def intervened(
    result: dict,
    *,
    evidence: GuardrailEvidence | None = None,
    evidence_references: tuple[SafeReference, ...] = (),
    guardrail: str = "bedrock-converse",
) -> bool:
    """True when a Converse ``result`` shows a guardrail intervention.

    Bedrock signals an intervention via ``stopReason == "guardrail_intervened"``.
    """
    blocked = bool(result) and result.get("stopReason") == "guardrail_intervened"
    if blocked and evidence is not None:
        evidence.intervention(
            guardrail=guardrail,
            plane="llm",
            stage="both",
            reason_code="guardrail_intervened",
            references=evidence_references,
        )
    return blocked


def assessment_of(result: dict) -> Any:
    """Extract the guardrail trace assessment from a Converse result (or None)."""
    return ((result or {}).get("trace") or {}).get("guardrail")
