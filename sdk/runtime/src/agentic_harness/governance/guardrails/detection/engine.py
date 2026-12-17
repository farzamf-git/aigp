"""Concrete guardrails implementing the ``agentic_harness.shared.contracts.Guardrail`` contract.

Each plane's mechanism (code detectors, the Bedrock Guardrail resource, the
native LLM-bound guardrail) is wrapped here in an object that satisfies the
:class:`agentic_harness.shared.contracts.Guardrail` protocol: it carries a declarative
:class:`GuardrailSpec` (name, plane, stage, optional prompt binding) and an
``evaluate`` that returns a :class:`GuardrailResult`. Callers depend only on the
contract, so the three planes are interchangeable at a boundary.

These engines also expose their :class:`GuardrailSpec` so a caller can register
them into ``agentic_harness.control_plane.registry`` for discovery without importing this package's
executable engines.
"""

from __future__ import annotations

from collections.abc import Iterable
from typing import Any

from agentic_harness.governance.guardrails.detection.pii import Detector, scan
from agentic_harness.governance.guardrails.integrations.evidence import GuardrailEvidence
from agentic_harness.shared.contracts import SafeReference
from agentic_harness.shared.contracts.guardrails import (
    GuardrailPlane,
    GuardrailResult,
    GuardrailSpec,
    GuardrailStage,
    PromptBinding,
)


class CodeGuardrail:
    """A code-plane guardrail: deterministic PII detection over a value.

    Wraps the :func:`agentic_harness.governance.guardrails.detection.scan` mechanism as a contract
    object. ``allowed`` is False (and ``intervened`` True) when any detector
    matches; ``findings`` carries PII-free detail (detector name + location, not
    the matched text) for audit.
    """

    def __init__(
        self,
        name: str,
        *,
        detectors: Iterable[Detector | str] | None = None,
        stage: GuardrailStage = GuardrailStage.BOTH,
        description: str | None = None,
        prompt_binding: PromptBinding | None = None,
        evidence: GuardrailEvidence | None = None,
    ) -> None:
        self._name = name
        self._detectors = tuple(detectors) if detectors is not None else None
        self._evidence = evidence
        self._spec = GuardrailSpec(
            name=name,
            plane=GuardrailPlane.CODE,
            stage=stage,
            description=description,
            prompt_binding=prompt_binding,
            attributes={"detectors": [_detector_name(d) for d in (self._detectors or ())]},
        )

    @property
    def spec(self) -> GuardrailSpec:
        return self._spec

    def evaluate(
        self,
        value: Any,
        *,
        stage: GuardrailStage | None = None,
        evidence_references: tuple[SafeReference, ...] = (),
    ) -> GuardrailResult:
        findings = scan(value, detectors=self._detectors)
        resolved_stage = stage or self._spec.stage
        # Audit detail is PII-free: detector name + location only, never the match.
        detail = tuple({"detector": f.detector, "location": f.location} for f in findings)
        result = GuardrailResult(
            guardrail=self._name,
            plane=GuardrailPlane.CODE,
            stage=resolved_stage,
            allowed=not findings,
            intervened=bool(findings),
            reason=None if not findings else "pii_detected",
            findings=detail,
        )
        if findings and self._evidence is not None:
            self._evidence.intervention(
                guardrail=self._name,
                plane=GuardrailPlane.CODE.value,
                stage=resolved_stage.value,
                reason_code="pii_detected",
                finding_count=len(findings),
                references=evidence_references,
            )
        return result


def _detector_name(d: Detector | str) -> str:
    return d if isinstance(d, str) else d.name
