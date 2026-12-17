"""The guardrail contracts every guardrail engine implements.

A guardrail is a contract at a component boundary, so its protocol lives with
the other component contracts rather than inside any one enforcement engine.
``agentic_harness.governance.guardrails`` provides three engine planes (offline code, the Bedrock
Guardrail resource API, and the native guardrail bound to LLM invocation); each
concrete guardrail implements :class:`Guardrail` here.

This module defines only the *contract* — plane, stage, optional prompt binding,
and the ``evaluate`` protocol — plus a small immutable result type. It has no
regex, no boto3, and no dependency on the engines, so contracts stays at the
bottom of the dependency graph.
"""

from __future__ import annotations

from enum import StrEnum
from typing import Any, Protocol, runtime_checkable

from pydantic import Field

from agentic_harness.shared.contracts.schema import ImmutableSchema


class GuardrailPlane(StrEnum):
    """Where a guardrail is enforced."""

    #: Deterministic, offline, in-process checks (regex/rules): PII, injection.
    CODE = "code"
    #: The managed AWS Bedrock Guardrail resource (ApplyGuardrail / policies).
    BEDROCK_API = "bedrock_api"
    #: The native Bedrock guardrail bound to an LLM invocation (Converse config).
    LLM = "llm"


class GuardrailStage(StrEnum):
    """Which side of a boundary a guardrail inspects."""

    INPUT = "input"
    OUTPUT = "output"
    BOTH = "both"


class PromptBinding(ImmutableSchema):
    """Binds a guardrail to a prompt (or a section of one).

    ``prompt_ref`` is an opaque reference produced by ``agentic_harness.shared.prompts`` (an
    artifact/version ref); ``section`` optionally narrows the binding to one
    composed section (e.g. ``safety`` or ``output_format``). Keeping this as an
    opaque reference avoids a hard dependency on the prompt package.
    """

    prompt_ref: str
    section: str | None = None


class GuardrailResult(ImmutableSchema):
    """The outcome of evaluating one guardrail against a value.

    ``allowed`` is the decision; ``intervened`` marks that the guardrail changed
    or blocked content; ``findings`` carries engine-specific, PII-free detail
    (detector names, policy ids, redaction locations) for audit.
    """

    guardrail: str
    plane: GuardrailPlane
    stage: GuardrailStage
    allowed: bool = True
    intervened: bool = False
    reason: str | None = None
    findings: tuple[dict[str, Any], ...] = ()


class GuardrailSpec(ImmutableSchema):
    """Declarative metadata describing a guardrail, for registry + discovery.

    This is the record kind ``agentic_harness.control_plane.registry`` catalogs. It names the
    guardrail, its plane and stage, any prompt binding, and free-form
    ``attributes`` (e.g. Bedrock policy types, detector ids) — without the
    executable engine, so it can be listed and inspected without importing boto3
    or the engines.
    """

    name: str
    plane: GuardrailPlane
    stage: GuardrailStage = GuardrailStage.BOTH
    description: str | None = None
    prompt_binding: PromptBinding | None = None
    attributes: dict[str, Any] = Field(default_factory=dict)


@runtime_checkable
class Guardrail(Protocol):
    """The protocol every concrete guardrail implements.

    An engine (``agentic_harness.governance.guardrails``) supplies objects that satisfy this
    Protocol. Callers depend only on this contract, so a code-plane regex
    guardrail, a Bedrock policy, and a native LLM-bound guardrail are all
    interchangeable at the boundary.
    """

    @property
    def spec(self) -> GuardrailSpec:
        """Declarative metadata (name, plane, stage, binding) for this guardrail."""
        ...

    def evaluate(self, value: Any, *, stage: GuardrailStage | None = None) -> GuardrailResult:
        """Evaluate ``value`` and return a :class:`GuardrailResult`.

        ``stage`` optionally narrows evaluation to one side of the boundary; when
        omitted the guardrail uses its declared stage.
        """
        ...
